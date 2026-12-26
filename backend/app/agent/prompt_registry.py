"""提示词模板与版本注册表（P3-07）。

系统提示词按 ``agent_type`` 与版本号以纯文本文件入库：
``app/agent/prompts/<agent_type>/<prompt_version>.md``。本模块登记每个已注册
版本的元数据与内容哈希，供智能体会话写入 ``prompt_version`` 与结构化日志。

约定：

- 内容哈希为规范化 UTF-8 文本（换行统一为 LF、去除末尾空行后以单个换行结尾）
  的 SHA-256；与文件的原始字节哈希在 LF 行尾下一致。
- 提示词内容任何改动都必须发布新版本（如 ``v0.3``）并登记新哈希与变更原因，
  不得原地修改已注册版本；加载时哈希不一致会直接报错，避免静默漂移。
- ``status`` 只描述已完成的验证层级：v0.2 已完成静态走查，并于 2026-12-22 按 P3-30
  补充真实大模型运行证据（图像推理使用替身输入，见公开测试记录 `docs/testing/`）；v0.3
  于 2026-12-26 采纳队长 4 份提示词评审提案（私有仓 2026-12-25 captain-prompt-*）并同步
  IL6638 分块字段修复，状态保持“运行验证中”；在真实推理服务与完整部署环境闭环前不标记“已验证”。
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from types import MappingProxyType
from typing import Literal

# 与接口规范 1.3 节/智能体方案设计 1.2 节的智能体类型编码保持一致
AgentType = Literal["analysis", "market_match", "copywriting", "chat"]
PromptStatus = Literal["静态走查通过", "运行验证中", "已验证"]

PROMPTS_DIR = Path(__file__).resolve().parent / "prompts"
CURRENT_PROMPT_VERSION = "v0.3"

VALID_PROMPT_STATUSES: frozenset[str] = frozenset({"静态走查通过", "运行验证中", "已验证"})


class PromptRegistryError(RuntimeError):
    """提示词注册表异常：类型未注册、文件缺失或内容哈希与登记不一致。"""


@dataclass(frozen=True, slots=True)
class PromptVersion:
    """一个已注册的提示词版本。"""

    agent_type: AgentType
    prompt_version: str
    content: str
    content_hash: str
    created_at: str
    change_reason: str
    status: PromptStatus
    baseline_cases: tuple[str, ...]
    relative_path: str

    def state_fields(self) -> dict[str, str]:
        """写入智能体会话 State 的最小版本标识（不含提示词正文）。"""

        return {"prompt_version": self.prompt_version}

    def log_fields(self) -> dict[str, str]:
        """写入结构化日志的提示词标识，用于按版本追溯调用。"""

        return {
            "agent_type": self.agent_type,
            "prompt_version": self.prompt_version,
            "prompt_hash": self.content_hash,
        }


@dataclass(frozen=True, slots=True)
class _PromptRegistration:
    """注册表中的静态登记信息。"""

    prompt_version: str
    content_hash: str
    created_at: str
    change_reason: str
    status: PromptStatus
    baseline_cases: tuple[str, ...]


# v0.3 登记信息：在 v0.2 基础上采纳 2026-12-25 队长提示词评审提案（analysis/market_match/
# copywriting/chat 四组，见私有仓 docs/research/llm-interactions/2026-12-25-day11-captain-prompt-*），
# 并同步 IL6638 修复后的 search_knowledge 字段说明（doc_id 原文档 ID、chunk_id 分块标识、
# search_mode/query_version 降级披露）。哈希按规范化文本计算；任何内容改动都必须升版。
_REGISTRATIONS: Mapping[AgentType, _PromptRegistration] = MappingProxyType(
    {
        "analysis": _PromptRegistration(
            prompt_version="v0.3",
            content_hash="4ce3f39a2136b9718213813480990b35de1935383f4825b350269ac9808a3d1a",
            created_at="2026-12-26T02:50:00Z",
            change_reason=(
                "采纳队长 analysis 提示词评审提案：去内部节点名/框架名；概率不等于准确率，"
                "0.8+ 严禁写识别可靠；grad_cam/style 空字段如实标注未提供或未训练，"
                "区分 VL 降级与模型未输出；引用 doc_id 与 chunk_id"
            ),
            status="运行验证中",
            baseline_cases=("P-01", "P-04", "P-05", "P-08"),
        ),
        "market_match": _PromptRegistration(
            prompt_version="v0.3",
            content_hash="a8cd61411c89d0d3933393476fe153bedc0b93412f6bd07087878662e865e7d6",
            created_at="2026-12-26T02:50:00Z",
            change_reason=(
                "采纳队长 market_match 提示词评审提案：去内部标识；强制披露"
                "样本价格区间中点中位数（含流拍起拍价与估价）口径、数据截止时间与非实时声明"
            ),
            status="运行验证中",
            baseline_cases=("P-02", "P-03", "P-08"),
        ),
        "copywriting": _PromptRegistration(
            prompt_version="v0.3",
            content_hash="4f732f863d8304f82fa1ee04b2e32259ec856a25af4b27ee64b234ff404d7944",
            created_at="2026-12-26T02:50:00Z",
            change_reason=(
                "采纳队长 copywriting 提示词评审提案：修正 publish_work 为 6 个必填参数并移除"
                "content_type 错误参数；补 generate_copywriting 英文枚举映射；未证实卖点拒写并解释"
            ),
            status="运行验证中",
            baseline_cases=("P-07", "P-08"),
        ),
        "chat": _PromptRegistration(
            prompt_version="v0.3",
            content_hash="73b443bf70a30892db7daa70fa32efee0ba8474f5c2b512549710be995566b0e",
            created_at="2026-12-26T02:50:00Z",
            change_reason=(
                "采纳队长 chat 提示词评审提案：工艺概念先检索再答；披露 degraded/search_mode/"
                "query_version 降级；按修复后的 doc_id 与 chunk_id 区分引用；不引用截断片段"
            ),
            status="运行验证中",
            baseline_cases=("P-06",),
        ),
    }
)


def normalize_prompt_text(text: str) -> str:
    """统一提示词文本为 LF 行尾并去除末尾空行，保留正文内部的空行与缩进。"""

    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")
    while lines and lines[-1] == "":
        lines.pop()
    return "\n".join(lines) + "\n"


def compute_content_hash(text: str) -> str:
    """计算规范化提示词文本的 SHA-256 十六进制摘要。"""

    return hashlib.sha256(normalize_prompt_text(text).encode("utf-8")).hexdigest()


@lru_cache(maxsize=1)
def _load_registry() -> Mapping[str, PromptVersion]:
    entries: dict[AgentType, PromptVersion] = {}
    for agent_type, registration in _REGISTRATIONS.items():
        relative_path = f"{agent_type}/{registration.prompt_version}.md"
        path = PROMPTS_DIR / agent_type / f"{registration.prompt_version}.md"
        if not path.is_file():
            raise PromptRegistryError(f"提示词文件缺失：{relative_path}")
        content = normalize_prompt_text(path.read_text(encoding="utf-8"))
        content_hash = compute_content_hash(content)
        if content_hash != registration.content_hash:
            raise PromptRegistryError(
                f"提示词文件与注册哈希不一致：{relative_path}；" "修改提示词内容必须发布新版本并登记新的内容哈希"
            )
        if registration.status not in VALID_PROMPT_STATUSES:
            raise PromptRegistryError(f"提示词状态不合法：{agent_type}@{registration.prompt_version}")
        entries[agent_type] = PromptVersion(
            agent_type=agent_type,
            prompt_version=registration.prompt_version,
            content=content,
            content_hash=content_hash,
            created_at=registration.created_at,
            change_reason=registration.change_reason,
            status=registration.status,
            baseline_cases=registration.baseline_cases,
            relative_path=relative_path,
        )
    return MappingProxyType(entries)


def get_prompt(agent_type: AgentType) -> PromptVersion:
    """返回指定智能体类型的当前注册提示词版本。"""

    try:
        return _load_registry()[agent_type]
    except KeyError as exc:
        raise PromptRegistryError(f"未注册的智能体类型：{agent_type}") from exc


def list_prompts() -> tuple[PromptVersion, ...]:
    """按注册顺序返回全部已注册提示词，供巡检与检查点核对。"""

    return tuple(_load_registry().values())


def clear_prompt_cache() -> None:
    """清除注册表缓存；仅供测试验证文件哈希校验逻辑时使用。"""

    _load_registry.cache_clear()
