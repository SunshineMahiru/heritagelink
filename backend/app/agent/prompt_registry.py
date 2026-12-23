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
  补充真实大模型运行证据（图像推理使用替身输入，见公开测试记录 `docs/testing/`），状态置为
  “运行验证中”；在真实推理服务与完整部署环境闭环前不标记“已验证”。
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
CURRENT_PROMPT_VERSION = "v0.2"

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


# v0.2 登记信息：内容来自《智能体方案设计》3.1~3.4 节系统提示词。
# 哈希在提示词文件首次入库时按规范化文本计算；任何内容改动都必须升版。
_REGISTRATIONS: Mapping[AgentType, _PromptRegistration] = MappingProxyType(
    {
        "analysis": _PromptRegistration(
            prompt_version="v0.2",
            content_hash="b96e9e90c6a1479bf7b95c426ba8b02ca44815a194232eec36a3f7c6fb598233",
            created_at="2026-12-18T06:02:21Z",
            change_reason="初始入库：作品分析智能体系统提示词 v0.2（智能体方案设计 3.1 节）",
            status="运行验证中",
            baseline_cases=("P-01", "P-04", "P-05", "P-08"),
        ),
        "market_match": _PromptRegistration(
            prompt_version="v0.2",
            content_hash="a5d8cfeaf73e7557ca6b87a5ba48d008396db881a8541296884196c99d0a64c5",
            created_at="2026-12-18T06:02:21Z",
            change_reason="初始入库：市场匹配智能体系统提示词 v0.2（智能体方案设计 3.2 节）",
            status="运行验证中",
            baseline_cases=("P-02", "P-03", "P-08"),
        ),
        "copywriting": _PromptRegistration(
            prompt_version="v0.2",
            content_hash="1372c54dd1682d7993abf8afd0304b5920aef1f600a67bdb902cded689091ab3",
            created_at="2026-12-18T06:02:21Z",
            change_reason="初始入库：文案生成智能体系统提示词 v0.2（智能体方案设计 3.3 节）",
            status="运行验证中",
            baseline_cases=("P-07", "P-08"),
        ),
        # 通用对话为 P1 范围：文件先入库登记，P0 不做运行验证（EV-09 标注未验证）
        "chat": _PromptRegistration(
            prompt_version="v0.2",
            content_hash="23aede5d8b135e54090fdfd41fe6e50c589ae42859fd186ed868ba0c01806437",
            created_at="2026-12-18T06:02:21Z",
            change_reason="初始入库：通用对话 ReAct 系统提示词 v0.2（智能体方案设计 3.4 节，P1 范围）",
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
