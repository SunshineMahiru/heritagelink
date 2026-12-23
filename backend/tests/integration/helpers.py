"""集成测试公共辅助：测试配置、假模型/推理客户端与数据库种子。"""

from __future__ import annotations

import json
import re
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import text

from app.core.config import Settings
from app.llm.gateway import LLMResult
from app.services.inference import InferencePrediction


def integration_settings(database_url: str, redis_url: str | None, tmp_path) -> Settings:
    normalized = database_url
    if normalized.startswith("postgresql://"):
        normalized = "postgresql+psycopg://" + normalized[len("postgresql://") :]
    return Settings(
        _env_file=None,
        app_env="test",
        database_url=normalized,
        redis_url=redis_url,
        jwt_secret_key="integration-test-secret-key",
        upload_dir=str(tmp_path / "uploads"),
        app_base_url="http://testserver",
        storage_backend="local",
        inference_base_url=None,
        llm_base_url=None,
        llm_api_key=None,
        llm_text_model=None,
        llm_text_fallback=None,
        llm_vl_model=None,
        llm_vl_fallback=None,
    )


def default_prediction(**overrides: Any) -> InferencePrediction:
    payload: dict[str, Any] = {
        "craft_type": "ceramic",
        "craft_confidence": 0.92,
        "sub_type": "blue_and_white",
        "sub_confidence": 0.88,
        "style_tags": [{"code": "traditional_pattern", "confidence": 0.82}],
        "style_vector": [0.01] * 512,
        "style_embedding_model": "test-vit-b16",
        "style_embedding_version": "v1",
        "complexity_score": 62.5,
        "complexity_components": {"rule": "complexity-v1"},
        "quality_score": None,
        "grad_cam_urls": ["https://example.invalid/gradcam/work.png"],
        "style_description": None,
        "visible_details": [],
        "model_versions": {"classifier": "test-cls-v1", "vl": "test-vl-v1"},
        "inference_time": 0.42,
        "analysis_version": "analysis-v1",
        "degraded": False,
        "degradation_reasons": [],
    }
    payload.update(overrides)
    return InferencePrediction(**payload)


class FakeInference:
    def __init__(self, prediction: InferencePrediction | None = None, error: Exception | None = None) -> None:
        self.prediction = prediction or default_prediction()
        self.error = error
        self.calls: list[dict[str, Any]] = []

    async def predict(self, *, work_id: int, images: list[dict[str, Any]], vl_image_limit: int = 1):
        self.calls.append({"work_id": work_id, "images": images, "vl_image_limit": vl_image_limit})
        if self.error is not None:
            raise self.error
        return self.prediction


class FakeLLM:
    """按提示词类型返回结构化 JSON 的假文本/视觉模型客户端。"""

    def __init__(self, *, fail_text: bool = False, fail_vision: bool = False, bad_copy: bool = False) -> None:
        self.fail_text = fail_text
        self.fail_vision = fail_vision
        self.bad_copy = bad_copy
        self.calls: list[tuple[str, Any]] = []

    async def chat_text(self, messages, **kwargs):
        self.calls.append(("text", {"messages": messages, "kwargs": kwargs}))
        if self.fail_text:
            raise RuntimeError("fake llm unavailable")
        system = str(messages[0].get("content", "")) if messages else ""
        user = "\n".join(str(item.get("content", "")) for item in messages[1:])
        if "作品分析智能体" in system:
            doc_ids = [int(value) for value in re.findall(r'"doc_id":\s*(\d+)', user)]
            reference_id = doc_ids[0] if doc_ids else 1
            suggestions = [
                {
                    "category": "工艺",
                    "priority": "high",
                    "title": "加强分水层次过渡",
                    "detail": "依据知识库中的分水技法资料，建议在青花层次过渡处控制料水比例。",
                    "reference": {
                        "doc_id": reference_id,
                        "chunk_id": reference_id,
                        "title": "青花瓷分水技法",
                        "source": "测试资料",
                    },
                }
            ]
            if len(doc_ids) > 1:
                suggestions.append(
                    {
                        "category": "设计",
                        "priority": "medium",
                        "title": "优化纹样留白",
                        "detail": "参考纹样构图资料，在主体纹样周围保留适当留白。",
                        "reference": {
                            "doc_id": doc_ids[-1],
                            "chunk_id": doc_ids[-1],
                            "title": "纹样构图",
                            "source": "测试资料",
                        },
                    }
                )
            return LLMResult(
                content=json.dumps({"suggestions": suggestions}, ensure_ascii=False),
                model="fake-text-model",
                finish_reason="stop",
                usage={"total_tokens": 30, "prompt_tokens": 20, "completion_tokens": 10},
            )
        if "营销文案智能体" in system:
            match = re.search(r"请为以下版本各生成一份文案：(\[.*?\])", user)
            versions = json.loads(match.group(1)) if match else ["ecommerce", "social", "exhibition"]
            if self.bad_copy:
                copies = [{"version": "ecommerce", "title": "保证成交", "content": "全网最低价，必涨", "fact_refs": []}]
            else:
                copies = [
                    {
                        "version": version,
                        "title": f"青花缠枝莲纹梅瓶-{version}",
                        "content": f"这是一件景德镇青花缠枝莲纹梅瓶的{version}版本介绍，手工绘制传统纹样。",
                        "fact_refs": ["work.title", "work.description"],
                    }
                    for version in versions
                ]
            return LLMResult(
                content=json.dumps({"copies": copies}, ensure_ascii=False),
                model="fake-text-model",
                finish_reason="stop",
                usage={"total_tokens": 50, "prompt_tokens": 30, "completion_tokens": 20},
            )
        if "通用对话智能体" in system:
            return LLMResult(
                content="根据当前资料，这是一条模拟的通用回答。",
                model="fake-text-model",
                finish_reason="stop",
                usage={"total_tokens": 10},
            )
        return LLMResult(content="{}", model="fake-text-model", finish_reason="stop", usage={"total_tokens": 5})

    async def chat_vision(self, prompt: str, image_url: str, **kwargs):
        self.calls.append(("vision", {"image_url": image_url}))
        if self.fail_vision:
            raise RuntimeError("fake vision unavailable")
        review = {
            key: {"score": 4, "reason": "可见工艺细节较完整"}
            for key in ("craftsmanship", "design", "material", "technique", "innovation")
        }
        payload = {
            "style_description": "瓶身绘制缠枝莲纹，青花发色沉稳，分水层次清晰。",
            "visible_details": ["缠枝莲纹", "青花分水层次"],
            "quality_score": 82,
            "vl_review": review,
        }
        return LLMResult(
            content=json.dumps(payload, ensure_ascii=False),
            model="fake-vl-model",
            finish_reason="stop",
            usage={"total_tokens": 20},
        )


async def seed_inheritor(database, *, username: str = "artist_01", certified: bool = True) -> tuple[int, int]:
    async with database.session_factory() as session:
        user_id = (
            await session.execute(
                text(
                    "INSERT INTO users (username, email, password_hash, role, is_active, is_verified) "
                    "VALUES (:username, :email, 'x', 'inheritor', TRUE, TRUE) RETURNING id"
                ),
                {"username": username, "email": f"{username}@example.com"},
            )
        ).scalar_one()
        profile_id = (
            await session.execute(
                text(
                    "INSERT INTO inheritor_profiles "
                    "(user_id, real_name, craft_types, sub_types, region, cert_status, is_certified) "
                    "VALUES (:user_id, '张三', CAST(:crafts AS varchar[]), CAST(:subs AS varchar[]), '江西景德镇', "
                    ":cert_status, :is_certified) RETURNING id"
                ),
                {
                    "user_id": user_id,
                    "crafts": ["ceramic", "embroidery"],
                    "subs": ["blue_and_white", "su_xiu"],
                    "cert_status": "verified" if certified else "unverified",
                    "is_certified": certified,
                },
            )
        ).scalar_one()
        await session.commit()
    return int(user_id), int(profile_id)


async def seed_buyer(database, *, username: str = "buyer_01", buyer_type: str = "collector") -> int:
    async with database.session_factory() as session:
        user_id = (
            await session.execute(
                text(
                    "INSERT INTO users (username, email, password_hash, role, is_active, is_verified) "
                    "VALUES (:username, :email, 'x', 'buyer', TRUE, TRUE) RETURNING id"
                ),
                {"username": username, "email": f"{username}@example.com"},
            )
        ).scalar_one()
        await session.execute(
            text(
                "INSERT INTO buyer_profiles "
                "(user_id, company_name, buyer_type, interested_crafts, budget_min, budget_max) "
                "VALUES (:user_id, '测试收藏机构', :buyer_type, CAST(:crafts AS varchar[]), 1000.00, 10000.00)"
            ),
            {"user_id": user_id, "buyer_type": buyer_type, "crafts": ["ceramic", "embroidery"]},
        )
        await session.commit()
    return int(user_id)


async def seed_work(
    database,
    *,
    profile_id: int,
    owner_user_id: int,
    status: str = "draft",
    craft_type: str = "ceramic",
    sub_type: str = "blue_and_white",
    title: str = "青花缠枝莲纹梅瓶",
    description: str = "景德镇手工拉坯绘制青花缠枝莲纹。",
    with_image: bool = True,
) -> tuple[int, int | None]:
    async with database.session_factory() as session:
        work_id = (
            await session.execute(
                text(
                    "INSERT INTO works (inheritor_id, title, description, craft_type, sub_type, style_tags, status) "
                    "VALUES (:inheritor_id, :title, :description, :craft_type, :sub_type, "
                    "CAST(:tags AS varchar[]), :status) RETURNING id"
                ),
                {
                    "inheritor_id": profile_id,
                    "title": title,
                    "description": description,
                    "craft_type": craft_type,
                    "sub_type": sub_type,
                    "tags": ["traditional_pattern"] if craft_type == "ceramic" else ["realistic_delicate"],
                    "status": status,
                },
            )
        ).scalar_one()
        image_id = None
        if with_image:
            image_id = (
                await session.execute(
                    text(
                        "INSERT INTO work_images "
                        "(owner_user_id, work_id, purpose, original_url, thumbnail_url, sort_order, is_primary, "
                        "width, height, file_size, sha256) "
                        "VALUES (:owner, :work_id, 'work', :original, :thumb, 0, TRUE, 800, 800, 1024, :sha) "
                        "RETURNING id"
                    ),
                    {
                        "owner": owner_user_id,
                        "work_id": work_id,
                        "original": f"/api/v1/files/work/users/{owner_user_id}/test.png",
                        "thumb": f"/api/v1/files/derived/users/{owner_user_id}/test_thumb.jpg",
                        "sha": "a" * 64,
                    },
                )
            ).scalar_one()
        await session.commit()
    return int(work_id), int(image_id) if image_id is not None else None


async def seed_knowledge(database, *, craft_type: str = "ceramic", sub_type: str = "blue_and_white") -> int:
    async with database.session_factory() as session:
        parent_id = (
            await session.execute(
                text(
                    "INSERT INTO knowledge_docs (craft_type, sub_type, title, content, source, doc_type, "
                    "chunk_index, parent_doc_id, index_status) "
                    "VALUES (:craft, :sub, '青花瓷分水技法', '青花瓷分水技法总述', '测试资料', 'technique', "
                    "0, NULL, 'indexed') "
                    "RETURNING id"
                ),
                {"craft": craft_type, "sub": sub_type},
            )
        ).scalar_one()
        content = (
            "ceramic blue_and_white 技法 工艺 建议 青花分水技法：通过料水比例控制青花层次，"
            "分水时可先淡后浓，保持笔触过渡自然。纹样构图应注意疏密与留白。"
        )
        zero_embedding = "[" + ",".join("0" for _ in range(768)) + "]"
        chunk_id = (
            await session.execute(
                text(
                    "INSERT INTO knowledge_docs (craft_type, sub_type, title, content, source, doc_type, "
                    "embedding, embedding_model, embedding_model_version, chunk_index, parent_doc_id, index_status) "
                    "VALUES (:craft, :sub, '青花瓷分水技法（知识分块）', :content, '测试资料', 'technique', "
                    "CAST(:embedding AS vector), 'bge-m3', 'test-v1', 0, :parent_id, 'indexed') RETURNING id"
                ),
                {
                    "craft": craft_type,
                    "sub": sub_type,
                    "content": content,
                    "embedding": zero_embedding,
                    "parent_id": parent_id,
                },
            )
        ).scalar_one()
        await session.commit()
    return int(chunk_id)


async def seed_market_samples(database, *, craft_type: str = "ceramic", sub_type: str = "blue_and_white") -> None:
    async with database.session_factory() as session:
        collected = date(2026, 12, 1)
        deadline = date(2026, 11, 30)
        prices = [(1000, 1500), (1200, 1800), (1500, 2200), (1800, 2600), (2000, 3200), (2500, 3500)]
        for low, high in prices:
            await session.execute(
                text(
                    "INSERT INTO market_seed_data "
                    "(craft_type, sub_type, style_tag, price_min, price_max, channel, source_url, "
                    "collected_at, data_deadline) "
                    "VALUES (:craft, :sub, 'traditional_pattern', :low, :high, 'ecommerce', :url, "
                    ":collected, :deadline)"
                ),
                {
                    "craft": craft_type,
                    "sub": sub_type,
                    "low": low,
                    "high": high,
                    "url": f"https://market.example.invalid/{low}",
                    "collected": collected,
                    "deadline": deadline,
                },
            )
        await session.commit()


def now_utc() -> datetime:
    return datetime.now(UTC)


def days_ago(days: int) -> datetime:
    return datetime.now(UTC) - timedelta(days=days)
