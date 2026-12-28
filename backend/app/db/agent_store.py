"""智能体会话、消息、工具调用、人工确认与作品分析 PostgreSQL 存储（P3-28）。

原生 SQL 与初始迁移 ``0001_initial_schema`` 对齐；会话检查点保存在
``agent_sessions.context.graph_state``（JSONB），分析结果按 ``work_id`` 唯一约束 upsert。
"""

from __future__ import annotations

import decimal
import json
from collections.abc import Mapping
from datetime import datetime
from typing import Any

from sqlalchemy import text

from app.core.errors import ApiError
from app.db.session import Database
from app.services.agent import (
    AgentConfirmationRecord,
    AgentMessageRecord,
    AgentSessionRecord,
    AgentToolCallRecord,
    WorkAnalysisRecord,
)
from app.services.works import WorkImageRecord, WorkRecord

_SESSION_COLUMNS = (
    "id, user_id, work_id, session_type, status, phase, resumable_phase, context, current_step, "
    "progress, last_message_preview, prompt_version, total_tokens, total_latency, created_at, updated_at"
)
_MESSAGE_COLUMNS = "id, session_id, sender, content, content_type, sequence, created_at"
_TOOL_COLUMNS = (
    "id, session_id, tool_name, tool_input, tool_output, status, error_message, latency, "
    "tokens_used, estimated_cost, created_at"
)
_ANALYSIS_COLUMNS = (
    "id, work_id, task_id, analysis_version, craft_type_pred, craft_confidence, sub_type_pred, "
    "sub_confidence, style_tags, style_embedding_model, style_embedding_version, style_description, "
    "visible_details, complexity_score, quality_score, grad_cam_urls, vl_review, suggestions, "
    "market_analysis, generated_copy, model_version, inference_time, token_usage, created_at"
)
_WORK_SELECT = """
SELECT w.id, w.inheritor_id, ip.user_id AS inheritor_user_id, w.title, w.description,
       w.craft_type, w.sub_type, w.style_tags, w.status, w.review_status,
       w.price_min, w.price_max, w.price, w.view_count, w.like_count, w.favorite_count,
       w.version, w.published_at, w.archived_at, w.deleted_at, w.created_at, w.updated_at,
       ip.real_name AS display_name, u.avatar_url, ip.is_certified
FROM works w
JOIN inheritor_profiles ip ON ip.id = w.inheritor_id
JOIN users u ON u.id = ip.user_id
"""
_IMAGE_COLUMNS = (
    "id, owner_user_id, work_id, purpose, original_url, thumbnail_url, sort_order, is_primary, "
    "width, height, file_size, sha256, expires_at"
)
_SESSION_UPDATE_FIELDS = frozenset(
    {
        "status",
        "phase",
        "resumable_phase",
        "context",
        "current_step",
        "progress",
        "last_message_preview",
        "prompt_version",
        "total_tokens",
        "total_latency",
    }
)
_WORK_TRANSITION_FIELDS = frozenset({"archived_at", "published_at", "review_status", "price_min", "price_max", "price"})
_LIST_SORTS = {
    "updated_at_desc": "updated_at DESC, id DESC",
    "created_at_desc": "created_at DESC, id DESC",
    "created_at_asc": "created_at ASC, id ASC",
}


def _json_load(value: Any, default: Any) -> Any:
    if value is None:
        return default
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return default
    return value


def _work_from_row(row: Mapping[str, Any]) -> WorkRecord:
    data = dict(row)
    data["style_tags"] = list(data.get("style_tags") or [])
    return WorkRecord(**data)


def _image_from_row(row: Mapping[str, Any]) -> WorkImageRecord:
    return WorkImageRecord(**dict(row))


def _session_from_row(row: Mapping[str, Any]) -> AgentSessionRecord:
    data = dict(row)
    data["context"] = _json_load(data.get("context"), {})
    data["progress"] = float(data.get("progress") or 0.0)
    data["total_latency"] = float(data.get("total_latency") or 0.0)
    return AgentSessionRecord(**data)


def _message_from_row(row: Mapping[str, Any]) -> AgentMessageRecord:
    return AgentMessageRecord(**dict(row))


def _tool_from_row(row: Mapping[str, Any]) -> AgentToolCallRecord:
    data = dict(row)
    data["tool_input"] = _json_load(data.get("tool_input"), None)
    data["tool_output"] = _json_load(data.get("tool_output"), None)
    data["latency"] = float(data.get("latency") or 0.0)
    data["estimated_cost"] = float(data.get("estimated_cost") or 0.0)
    return AgentToolCallRecord(**data)


def _analysis_from_row(row: Mapping[str, Any]) -> WorkAnalysisRecord:
    data = dict(row)
    data["style_tags"] = _json_load(data.get("style_tags"), [])
    data["visible_details"] = list(data.get("visible_details") or [])
    data["grad_cam_urls"] = list(data.get("grad_cam_urls") or [])
    data["vl_review"] = _json_load(data.get("vl_review"), None)
    data["suggestions"] = _json_load(data.get("suggestions"), [])
    data["market_analysis"] = _json_load(data.get("market_analysis"), None)
    data["generated_copy"] = _json_load(data.get("generated_copy"), None)
    data["craft_confidence"] = float(data.get("craft_confidence") or 0.0)
    data["sub_confidence"] = float(data["sub_confidence"]) if data.get("sub_confidence") is not None else None
    data["complexity_score"] = float(data["complexity_score"]) if data.get("complexity_score") is not None else None
    data["quality_score"] = float(data["quality_score"]) if data.get("quality_score") is not None else None
    data["inference_time"] = float(data.get("inference_time") or 0.0)
    data.setdefault("style_vector", None)
    return WorkAnalysisRecord(**data)


class SqlAlchemyAgentStore:
    def __init__(self, database: Database) -> None:
        self._database = database

    # ------------------------------------------------------------------ 作品与档案
    async def get_inheritor_profile(self, user_id: int) -> tuple[int, bool] | None:
        query = text("SELECT id, is_certified FROM inheritor_profiles WHERE user_id = :user_id")
        async with self._database.session_factory() as session:
            row = (await session.execute(query, {"user_id": user_id})).mappings().one_or_none()
        return (int(row["id"]), bool(row["is_certified"])) if row else None

    async def get_work(self, work_id: int) -> WorkRecord | None:
        async with self._database.session_factory() as session:
            row = (
                (await session.execute(text(f"{_WORK_SELECT} WHERE w.id = :work_id"), {"work_id": work_id}))
                .mappings()
                .one_or_none()
            )
        return _work_from_row(row) if row else None

    async def images_for_work(self, work_id: int) -> list[WorkImageRecord]:
        query = text(
            f"SELECT {_IMAGE_COLUMNS} FROM work_images WHERE work_id = :work_id AND purpose = 'work' "
            "ORDER BY sort_order ASC, id ASC"
        )
        async with self._database.session_factory() as session:
            rows = (await session.execute(query, {"work_id": work_id})).mappings().all()
        return [_image_from_row(row) for row in rows]

    async def images_for_works(self, work_ids: list[int]) -> dict[int, list[WorkImageRecord]]:
        if not work_ids:
            return {}
        query = text(
            f"SELECT {_IMAGE_COLUMNS} FROM work_images WHERE work_id = ANY(:work_ids) AND purpose = 'work' "
            "ORDER BY work_id ASC, sort_order ASC, id ASC"
        )
        async with self._database.session_factory() as session:
            rows = (await session.execute(query, {"work_ids": work_ids})).mappings().all()
        grouped: dict[int, list[WorkImageRecord]] = {}
        for row in rows:
            image = _image_from_row(row)
            if image.work_id is not None:
                grouped.setdefault(image.work_id, []).append(image)
        return grouped

    async def transition_work_status(
        self, *, work_id: int, expected_status: str, new_status: str, fields: dict[str, Any] | None = None
    ) -> WorkRecord:
        sets = ["status = :new_status", "version = version + 1"]
        params: dict[str, Any] = {"work_id": work_id, "expected_status": expected_status, "new_status": new_status}
        for key, value in (fields or {}).items():
            if key not in _WORK_TRANSITION_FIELDS:
                raise ValueError(f"不支持的状态流转字段：{key}")
            sets.append(f"{key} = :{key}")
            params[key] = value
        query = text(
            f"UPDATE works SET {', '.join(sets)} WHERE id = :work_id AND status = :expected_status "
            "AND deleted_at IS NULL RETURNING id"
        )
        async with self._database.session_factory() as session:
            updated = (await session.execute(query, params)).scalar_one_or_none()
            if updated is None:
                raise ApiError(409, 40903, "作品当前状态不允许该操作")
            await session.commit()
        record = await self.get_work(work_id)
        assert record is not None
        return record

    async def list_works(self, query: dict[str, Any]) -> tuple[list[WorkRecord], int]:
        where = ["w.deleted_at IS NULL"]
        params: dict[str, Any] = {"limit": query["page_size"], "offset": (query["page"] - 1) * query["page_size"]}
        if query.get("public_only"):
            where.append("w.status = 'published' AND w.review_status IN ('not_required', 'approved')")
        if query.get("owner_user_id") is not None:
            where.append("ip.user_id = :owner_user_id")
            params["owner_user_id"] = query["owner_user_id"]
        if query.get("keyword"):
            where.append("(w.title ILIKE :keyword OR COALESCE(w.description, '') ILIKE :keyword)")
            params["keyword"] = f"%{query['keyword']}%"
        if query.get("craft_type"):
            where.append("w.craft_type = :craft_type")
            params["craft_type"] = query["craft_type"]
        if query.get("sub_type"):
            where.append("w.sub_type = :sub_type")
            params["sub_type"] = query["sub_type"]
        if query.get("styles"):
            where.append("w.style_tags && CAST(:styles AS varchar[])")
            params["styles"] = list(query["styles"])
        if query.get("status"):
            where.append("w.status = :status")
            params["status"] = query["status"]
        if query.get("inheritor_id") is not None:
            where.append("w.inheritor_id = :inheritor_id")
            params["inheritor_id"] = query["inheritor_id"]
        clause = " AND ".join(where)
        sort_sql = _LIST_SORTS.get(query.get("sort", "updated_at_desc"), _LIST_SORTS["updated_at_desc"])
        count_query = text(
            "SELECT COUNT(*) FROM works w JOIN inheritor_profiles ip ON ip.id = w.inheritor_id " f"WHERE {clause}"
        )
        data_query = text(f"{_WORK_SELECT} WHERE {clause} ORDER BY {sort_sql} LIMIT :limit OFFSET :offset")
        async with self._database.session_factory() as session:
            total = int((await session.execute(count_query, params)).scalar_one())
            rows = (await session.execute(data_query, params)).mappings().all()
        return [_work_from_row(row) for row in rows], total

    # ------------------------------------------------------------------ 作品分析
    async def get_work_analysis(self, work_id: int) -> WorkAnalysisRecord | None:
        query = text(f"SELECT {_ANALYSIS_COLUMNS} FROM work_analysis WHERE work_id = :work_id")
        async with self._database.session_factory() as session:
            row = (await session.execute(query, {"work_id": work_id})).mappings().one_or_none()
        return _analysis_from_row(row) if row else None

    async def save_work_analysis(self, record: WorkAnalysisRecord) -> WorkAnalysisRecord:
        vector_expr = "CAST(:style_vector AS vector)" if record.style_vector is not None else "NULL"
        query = text(
            "INSERT INTO work_analysis "
            "(work_id, task_id, analysis_version, craft_type_pred, craft_confidence, sub_type_pred, "
            "sub_confidence, style_tags, style_vector, style_embedding_model, style_embedding_version, "
            "style_description, visible_details, complexity_score, quality_score, grad_cam_urls, "
            "vl_review, suggestions, market_analysis, generated_copy, model_version, inference_time, token_usage) "
            "VALUES (:work_id, :task_id, :analysis_version, :craft_type_pred, :craft_confidence, :sub_type_pred, "
            ":sub_confidence, CAST(:style_tags AS jsonb), "
            f"{vector_expr}, :style_embedding_model, :style_embedding_version, :style_description, "
            "CAST(:visible_details AS text[]), :complexity_score, :quality_score, CAST(:grad_cam_urls AS text[]), "
            "CAST(:vl_review AS jsonb), CAST(:suggestions AS jsonb), CAST(:market_analysis AS jsonb), "
            "CAST(:generated_copy AS jsonb), :model_version, :inference_time, :token_usage) "
            "ON CONFLICT (work_id) DO UPDATE SET "
            "task_id = EXCLUDED.task_id, analysis_version = EXCLUDED.analysis_version, "
            "craft_type_pred = EXCLUDED.craft_type_pred, craft_confidence = EXCLUDED.craft_confidence, "
            "sub_type_pred = EXCLUDED.sub_type_pred, sub_confidence = EXCLUDED.sub_confidence, "
            "style_tags = EXCLUDED.style_tags, style_vector = EXCLUDED.style_vector, "
            "style_embedding_model = EXCLUDED.style_embedding_model, "
            "style_embedding_version = EXCLUDED.style_embedding_version, "
            "style_description = EXCLUDED.style_description, visible_details = EXCLUDED.visible_details, "
            "complexity_score = EXCLUDED.complexity_score, quality_score = EXCLUDED.quality_score, "
            "grad_cam_urls = EXCLUDED.grad_cam_urls, vl_review = EXCLUDED.vl_review, "
            "suggestions = EXCLUDED.suggestions, market_analysis = EXCLUDED.market_analysis, "
            "generated_copy = EXCLUDED.generated_copy, model_version = EXCLUDED.model_version, "
            "inference_time = EXCLUDED.inference_time, token_usage = EXCLUDED.token_usage, "
            "created_at = now() "
            f"RETURNING {_ANALYSIS_COLUMNS}"
        )
        params: dict[str, Any] = {
            "work_id": record.work_id,
            "task_id": record.task_id,
            "analysis_version": record.analysis_version[:50],
            "craft_type_pred": record.craft_type_pred,
            "craft_confidence": record.craft_confidence,
            "sub_type_pred": record.sub_type_pred,
            "sub_confidence": record.sub_confidence,
            "style_tags": json.dumps(record.style_tags, ensure_ascii=False),
            "style_embedding_model": record.style_embedding_model,
            "style_embedding_version": record.style_embedding_version,
            "style_description": record.style_description,
            "visible_details": list(record.visible_details),
            "complexity_score": record.complexity_score,
            "quality_score": record.quality_score,
            "grad_cam_urls": list(record.grad_cam_urls),
            "vl_review": json.dumps(record.vl_review, ensure_ascii=False) if record.vl_review is not None else None,
            "suggestions": json.dumps(record.suggestions, ensure_ascii=False),
            "market_analysis": (
                json.dumps(record.market_analysis, ensure_ascii=False) if record.market_analysis is not None else None
            ),
            "generated_copy": (
                json.dumps(record.generated_copy, ensure_ascii=False) if record.generated_copy is not None else None
            ),
            "model_version": record.model_version[:50],
            "inference_time": record.inference_time,
            "token_usage": record.token_usage,
        }
        if record.style_vector is not None:
            params["style_vector"] = "[" + ",".join(f"{float(item):.6f}" for item in record.style_vector) + "]"
        async with self._database.session_factory() as session:
            row = (await session.execute(query, params)).mappings().one()
            await session.commit()
        return _analysis_from_row(row)

    async def get_latest_pricing_confirmation(self, work_id: int) -> dict[str, Any] | None:
        query = text(
            "SELECT id, pricing_id, work_id, price_min, price_max, currency, note, confirmed_by, confirmed_at "
            "FROM pricing_confirmations WHERE work_id = :work_id ORDER BY confirmed_at DESC, id DESC LIMIT 1"
        )
        async with self._database.session_factory() as session:
            row = (await session.execute(query, {"work_id": work_id})).mappings().one_or_none()
        if row is None:
            return None
        data = dict(row)
        data["price_min"] = str(data["price_min"]) if data.get("price_min") is not None else None
        data["price_max"] = str(data["price_max"]) if data.get("price_max") is not None else None
        return data

    async def get_latest_analysis_session(self, work_id: int) -> AgentSessionRecord | None:
        query = text(
            f"SELECT {_SESSION_COLUMNS} FROM agent_sessions WHERE work_id = :work_id "
            "AND session_type = 'analysis' ORDER BY id DESC LIMIT 1"
        )
        async with self._database.session_factory() as session:
            row = (await session.execute(query, {"work_id": work_id})).mappings().one_or_none()
        return _session_from_row(row) if row else None

    async def get_user_preferences(self, user_id: int) -> dict[str, Any] | None:
        """聚合当前用户最近文案语气、定价成本与作品品类作为只读跨会话偏好（不跨用户）。"""

        query = text("""
            SELECT
              (SELECT cd.tone FROM copy_drafts cd
                 JOIN works w ON w.id = cd.work_id
                 JOIN inheritor_profiles ip ON ip.id = w.inheritor_id
                WHERE ip.user_id = :user_id AND cd.tone IS NOT NULL
                ORDER BY cd.created_at DESC, cd.id DESC LIMIT 1) AS copy_tone,
              (SELECT ps.material_cost FROM pricing_suggestions ps
                WHERE ps.requested_by = :user_id
                ORDER BY ps.created_at DESC, ps.id DESC LIMIT 1) AS material_cost,
              (SELECT ps.hours_spent FROM pricing_suggestions ps
                WHERE ps.requested_by = :user_id
                ORDER BY ps.created_at DESC, ps.id DESC LIMIT 1) AS hours_spent,
              (SELECT ps.hourly_rate FROM pricing_suggestions ps
                WHERE ps.requested_by = :user_id
                ORDER BY ps.created_at DESC, ps.id DESC LIMIT 1) AS hourly_rate,
              (SELECT w.craft_type FROM works w
                 JOIN inheritor_profiles ip ON ip.id = w.inheritor_id
                WHERE ip.user_id = :user_id AND w.deleted_at IS NULL
                ORDER BY w.created_at DESC, w.id DESC LIMIT 1) AS craft_type,
              (SELECT w.sub_type FROM works w
                 JOIN inheritor_profiles ip ON ip.id = w.inheritor_id
                WHERE ip.user_id = :user_id AND w.deleted_at IS NULL
                ORDER BY w.created_at DESC, w.id DESC LIMIT 1) AS sub_type,
              (SELECT w.style_tags FROM works w
                 JOIN inheritor_profiles ip ON ip.id = w.inheritor_id
                WHERE ip.user_id = :user_id AND w.deleted_at IS NULL
                ORDER BY w.created_at DESC, w.id DESC LIMIT 1) AS style_tags
            """)
        async with self._database.session_factory() as session:
            row = (await session.execute(query, {"user_id": user_id})).mappings().one_or_none()
        if row is None:
            return None
        preferences: dict[str, Any] = {}
        for key in ("copy_tone", "material_cost", "hours_spent", "hourly_rate", "craft_type", "sub_type"):
            value = row.get(key)
            if value is not None:
                preferences[key] = format(value, "f") if isinstance(value, decimal.Decimal) else value
        style_tags = row.get("style_tags")
        if style_tags:
            preferences["style_tags"] = [str(item) for item in style_tags]
        return preferences or None

    # ------------------------------------------------------------------ 会话
    async def create_session(
        self,
        *,
        user_id: int,
        work_id: int | None,
        session_type: str,
        status: str,
        phase: str,
        context: dict[str, Any],
        current_step: str | None,
        prompt_version: str | None,
        now: datetime,
    ) -> AgentSessionRecord:
        query = text(
            "INSERT INTO agent_sessions "
            "(user_id, work_id, session_type, status, phase, context, current_step, prompt_version, "
            "created_at, updated_at) "
            "VALUES (:user_id, :work_id, :session_type, :status, :phase, CAST(:context AS jsonb), :current_step, "
            ":prompt_version, :now, :now) "
            f"RETURNING {_SESSION_COLUMNS}"
        )
        async with self._database.session_factory() as session:
            row = (
                (
                    await session.execute(
                        query,
                        {
                            "user_id": user_id,
                            "work_id": work_id,
                            "session_type": session_type,
                            "status": status,
                            "phase": phase,
                            "context": json.dumps(context, ensure_ascii=False),
                            "current_step": current_step,
                            "prompt_version": prompt_version,
                            "now": now,
                        },
                    )
                )
                .mappings()
                .one()
            )
            await session.commit()
        return _session_from_row(row)

    async def get_session(self, session_id: int) -> AgentSessionRecord | None:
        query = text(f"SELECT {_SESSION_COLUMNS} FROM agent_sessions WHERE id = :session_id")
        async with self._database.session_factory() as session:
            row = (await session.execute(query, {"session_id": session_id})).mappings().one_or_none()
        return _session_from_row(row) if row else None

    async def update_session(self, session_id: int, changes: dict[str, Any], *, now: datetime) -> AgentSessionRecord:
        sets: list[str] = []
        params: dict[str, Any] = {"session_id": session_id, "now": now}
        for key, value in changes.items():
            if key not in _SESSION_UPDATE_FIELDS:
                raise ValueError(f"不支持更新的会话字段：{key}")
            if key == "context":
                # 以 JSONB 合并方式写入，避免整段覆盖冲掉并发写入的软删除标记等字段。
                sets.append("context = COALESCE(context, '{}'::jsonb) || CAST(:context AS jsonb)")
                params["context"] = json.dumps(value, ensure_ascii=False)
            else:
                sets.append(f"{key} = :{key}")
                params[key] = value
        sets.append("updated_at = :now")
        query = text(f"UPDATE agent_sessions SET {', '.join(sets)} WHERE id = :session_id RETURNING {_SESSION_COLUMNS}")
        async with self._database.session_factory() as session:
            row = (await session.execute(query, params)).mappings().one_or_none()
            if row is None:
                await session.rollback()
                raise ApiError(404, 40401, "会话不存在")
            await session.commit()
        return _session_from_row(row)

    async def cas_update_session(
        self,
        session_id: int,
        *,
        expected_status: str,
        expected_phase: str,
        changes: dict[str, Any],
        now: datetime,
    ) -> AgentSessionRecord | None:
        """条件更新会话（CAS）：仅当当前 status/phase 与期望一致时推进，返回 None 表示已被并发处理。"""

        sets: list[str] = []
        params: dict[str, Any] = {
            "session_id": session_id,
            "expected_status": expected_status,
            "expected_phase": expected_phase,
            "now": now,
        }
        for key, value in changes.items():
            if key not in _SESSION_UPDATE_FIELDS:
                raise ValueError(f"不支持更新的会话字段：{key}")
            if key == "context":
                # 同样采用 JSONB 合并，保证 CAS 更新不会覆盖软删除标记。
                sets.append("context = COALESCE(context, '{}'::jsonb) || CAST(:context AS jsonb)")
                params["context"] = json.dumps(value, ensure_ascii=False)
            else:
                sets.append(f"{key} = :{key}")
                params[key] = value
        sets.append("updated_at = :now")
        query = text(
            f"UPDATE agent_sessions SET {', '.join(sets)} WHERE id = :session_id "
            f"AND status = :expected_status AND phase = :expected_phase RETURNING {_SESSION_COLUMNS}"
        )
        async with self._database.session_factory() as session:
            row = (await session.execute(query, params)).mappings().one_or_none()
            if row is None:
                await session.rollback()
                return None
            await session.commit()
        return _session_from_row(row)

    async def update_session_title(self, session_id: int, title: str, *, now: datetime) -> AgentSessionRecord:
        query = text(
            "UPDATE agent_sessions SET context = jsonb_set(COALESCE(context, '{}'::jsonb), "
            "'{session_title}', to_jsonb(CAST(:title AS text)), TRUE), updated_at = :now "
            f"WHERE id = :session_id RETURNING {_SESSION_COLUMNS}"
        )
        async with self._database.session_factory() as session:
            row = (
                (await session.execute(query, {"session_id": session_id, "title": title, "now": now}))
                .mappings()
                .one_or_none()
            )
            if row is None:
                await session.rollback()
                raise ApiError(404, 40401, "会话不存在")
            await session.commit()
        return _session_from_row(row)

    async def soft_delete_session(self, session_id: int, user_id: int, deleted_at_iso: str) -> bool:
        """在会话 context 中写入软删除标记；归属校验与写入在同一条 UPDATE 中完成。"""

        query = text(
            "UPDATE agent_sessions SET context = jsonb_set(COALESCE(context, '{}'::jsonb), "
            "'{deleted_at}', to_jsonb(CAST(:deleted_at AS text)), TRUE), updated_at = now() "
            "WHERE id = :session_id AND user_id = :user_id AND (context->>'deleted_at') IS NULL RETURNING id"
        )
        async with self._database.session_factory() as session:
            row = (
                await session.execute(
                    query,
                    {"session_id": session_id, "user_id": user_id, "deleted_at": deleted_at_iso},
                )
            ).scalar_one_or_none()
            await session.commit()
        return row is not None

    async def save_checkpoint(self, session_id: int, state: dict[str, Any]) -> None:
        query = text(
            "UPDATE agent_sessions SET context = jsonb_set(COALESCE(context, '{}'::jsonb), '{graph_state}', "
            "CAST(:state AS jsonb), TRUE), updated_at = now() WHERE id = :session_id"
        )
        async with self._database.session_factory() as session:
            await session.execute(query, {"session_id": session_id, "state": json.dumps(state, ensure_ascii=False)})
            await session.commit()

    async def list_sessions(self, query: dict[str, Any]) -> tuple[list[AgentSessionRecord], int]:
        where = ["1 = 1", "(context->>'deleted_at') IS NULL"]
        params: dict[str, Any] = {"limit": query["page_size"], "offset": (query["page"] - 1) * query["page_size"]}
        if query.get("user_id") is not None:
            where.append("user_id = :user_id")
            params["user_id"] = query["user_id"]
        if query.get("session_type"):
            where.append("session_type = :session_type")
            params["session_type"] = query["session_type"]
        if query.get("status"):
            where.append("status = :status")
            params["status"] = query["status"]
        if query.get("work_id") is not None:
            where.append("work_id = :work_id")
            params["work_id"] = query["work_id"]
        clause = " AND ".join(where)
        order = _LIST_SORTS.get(query.get("sort", "updated_at_desc"), _LIST_SORTS["updated_at_desc"])
        count_query = text(f"SELECT COUNT(*) FROM agent_sessions WHERE {clause}")
        data_query = text(
            f"SELECT {_SESSION_COLUMNS} FROM agent_sessions WHERE {clause} ORDER BY {order} LIMIT :limit OFFSET :offset"
        )
        async with self._database.session_factory() as session:
            total = int((await session.execute(count_query, params)).scalar_one())
            rows = (await session.execute(data_query, params)).mappings().all()
        return [_session_from_row(row) for row in rows], total

    # ------------------------------------------------------------------ 消息与工具记录
    async def add_message(
        self, *, session_id: int, sender: str, content: str, content_type: str = "text", now: datetime
    ) -> AgentMessageRecord:
        query = text(
            "INSERT INTO agent_messages (session_id, sender, content, content_type, sequence, created_at) "
            "SELECT :session_id, :sender, :content, :content_type, COALESCE(MAX(sequence), 0) + 1, :now "
            "FROM agent_messages WHERE session_id = :session_id RETURNING id, session_id, sender, content, "
            "content_type, sequence, created_at"
        )
        async with self._database.session_factory() as session:
            row = (
                (
                    await session.execute(
                        query,
                        {
                            "session_id": session_id,
                            "sender": sender,
                            "content": content,
                            "content_type": content_type,
                            "now": now,
                        },
                    )
                )
                .mappings()
                .one()
            )
            await session.commit()
        return _message_from_row(row)

    async def list_recent_messages(self, *, session_id: int, limit: int = 20) -> list[AgentMessageRecord]:
        query = text(
            f"SELECT {_MESSAGE_COLUMNS} FROM agent_messages WHERE session_id = :session_id "
            "ORDER BY sequence DESC, id DESC LIMIT :limit"
        )
        async with self._database.session_factory() as session:
            rows = (await session.execute(query, {"session_id": session_id, "limit": limit})).mappings().all()
        return [_message_from_row(row) for row in reversed(rows)]

    async def list_messages(
        self, *, session_id: int, after_sequence: int, page: int, page_size: int
    ) -> tuple[list[AgentMessageRecord], int]:
        where = "session_id = :session_id AND sequence > :after_sequence"
        params: dict[str, Any] = {
            "session_id": session_id,
            "after_sequence": after_sequence,
            "limit": page_size,
            "offset": (page - 1) * page_size,
        }
        count_query = text(f"SELECT COUNT(*) FROM agent_messages WHERE {where}")
        data_query = text(
            f"SELECT {_MESSAGE_COLUMNS} FROM agent_messages WHERE {where} ORDER BY sequence ASC, id ASC "
            "LIMIT :limit OFFSET :offset"
        )
        async with self._database.session_factory() as session:
            total = int((await session.execute(count_query, params)).scalar_one())
            rows = (await session.execute(data_query, params)).mappings().all()
        return [_message_from_row(row) for row in rows], total

    async def update_tool_call_output(self, tool_call_id: int, patch: dict[str, Any]) -> None:
        query = text(
            "UPDATE agent_tool_calls SET tool_output = COALESCE(tool_output, '{}'::jsonb) || CAST(:patch AS jsonb) "
            "WHERE id = :tool_call_id"
        )
        async with self._database.session_factory() as session:
            await session.execute(query, {"tool_call_id": tool_call_id, "patch": json.dumps(patch, ensure_ascii=False)})
            await session.commit()

    async def add_tool_call(
        self,
        *,
        session_id: int,
        tool_name: str,
        tool_input: dict[str, Any] | None,
        tool_output: dict[str, Any] | None,
        status: str,
        error_message: str | None,
        latency: float,
        tokens_used: int,
        estimated_cost: float,
        now: datetime,
    ) -> AgentToolCallRecord:
        query = text(
            "INSERT INTO agent_tool_calls "
            "(session_id, tool_name, tool_input, tool_output, status, error_message, latency, tokens_used, "
            "estimated_cost, created_at) "
            "VALUES (:session_id, :tool_name, CAST(:tool_input AS jsonb), CAST(:tool_output AS jsonb), :status, "
            ":error_message, :latency, :tokens_used, :estimated_cost, :now) "
            f"RETURNING {_TOOL_COLUMNS}"
        )
        async with self._database.session_factory() as session:
            row = (
                (
                    await session.execute(
                        query,
                        {
                            "session_id": session_id,
                            "tool_name": tool_name,
                            "tool_input": (
                                json.dumps(tool_input, ensure_ascii=False) if tool_input is not None else None
                            ),
                            "tool_output": (
                                json.dumps(tool_output, ensure_ascii=False) if tool_output is not None else None
                            ),
                            "status": status,
                            "error_message": error_message,
                            "latency": latency,
                            "tokens_used": tokens_used,
                            "estimated_cost": estimated_cost,
                            "now": now,
                        },
                    )
                )
                .mappings()
                .one()
            )
            await session.commit()
        return _tool_from_row(row)

    async def list_tool_calls(
        self, *, session_id: int, tool_name: str | None, status: str | None, page: int, page_size: int
    ) -> tuple[list[AgentToolCallRecord], int]:
        where = ["session_id = :session_id"]
        params: dict[str, Any] = {
            "session_id": session_id,
            "limit": page_size,
            "offset": (page - 1) * page_size,
        }
        if tool_name is not None:
            where.append("tool_name = :tool_name")
            params["tool_name"] = tool_name
        if status is not None:
            where.append("status = :status")
            params["status"] = status
        clause = " AND ".join(where)
        count_query = text(f"SELECT COUNT(*) FROM agent_tool_calls WHERE {clause}")
        data_query = text(
            f"SELECT {_TOOL_COLUMNS} FROM agent_tool_calls WHERE {clause} ORDER BY created_at ASC, id ASC "
            "LIMIT :limit OFFSET :offset"
        )
        async with self._database.session_factory() as session:
            total = int((await session.execute(count_query, params)).scalar_one())
            rows = (await session.execute(data_query, params)).mappings().all()
        return [_tool_from_row(row) for row in rows], total

    # ------------------------------------------------------------------ 人工确认
    async def add_confirmation(
        self,
        *,
        session_id: int,
        confirmation_type: str,
        action: str,
        modifications: dict[str, Any] | None,
        needs_copywriting: bool | None,
        confirmed_by: int,
        confirmed_at: datetime,
        content_hash: str | None,
    ) -> AgentConfirmationRecord:
        query = text(
            "INSERT INTO agent_confirmations "
            "(session_id, confirmation_type, action, modifications, needs_copywriting, confirmed_by, "
            "confirmed_at, content_hash) "
            "VALUES (:session_id, :confirmation_type, :action, CAST(:modifications AS jsonb), :needs_copywriting, "
            ":confirmed_by, :confirmed_at, :content_hash) "
            "RETURNING id, session_id, confirmation_type, action, modifications, needs_copywriting, "
            "confirmed_by, confirmed_at, content_hash"
        )
        async with self._database.session_factory() as session:
            row = (
                (
                    await session.execute(
                        query,
                        {
                            "session_id": session_id,
                            "confirmation_type": confirmation_type,
                            "action": action,
                            "modifications": (
                                json.dumps(modifications, ensure_ascii=False) if modifications is not None else None
                            ),
                            "needs_copywriting": needs_copywriting,
                            "confirmed_by": confirmed_by,
                            "confirmed_at": confirmed_at,
                            "content_hash": content_hash,
                        },
                    )
                )
                .mappings()
                .one()
            )
            await session.commit()
        data = dict(row)
        data["modifications"] = _json_load(data.get("modifications"), None)
        return AgentConfirmationRecord(**data)

    async def has_confirmation(self, session_id: int, confirmation_type: str, action: str) -> bool:
        query = text(
            "SELECT 1 FROM agent_confirmations WHERE session_id = :session_id "
            "AND confirmation_type = :confirmation_type AND action = :action LIMIT 1"
        )
        async with self._database.session_factory() as session:
            row = (
                await session.execute(
                    query,
                    {"session_id": session_id, "confirmation_type": confirmation_type, "action": action},
                )
            ).first()
        return row is not None
