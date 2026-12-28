"""幂等键服务（P3-12，接口规范 1.8 节）。

创建作品、创建分析任务、生成文案、保存草稿、确认定价与确认发布必须携带
``Idempotency-Key``：同一用户 + 方法 + 路由 + 键在有效期内，相同规范化请求体
返回首次响应，不同请求体返回 40901。记录存于 ``idempotency_records``。
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.core.errors import ApiError
from app.db.session import Database

IDEMPOTENCY_TTL = timedelta(hours=24)
_KEY_PATTERN = re.compile(r"^[\x21-\x7e]{1,128}$")


def validate_idempotency_key(key: str | None) -> str:
    """校验幂等键：必填、1~128 位可见 ASCII 字符、不含空白。"""

    if key is None or not key.strip():
        raise ApiError(400, 40001, "缺少幂等键 Idempotency-Key")
    value = key.strip()
    if not _KEY_PATTERN.match(value):
        raise ApiError(400, 40001, "幂等键格式不合法")
    return value


def canonical_request_hash(payload: Any) -> str:
    """规范化请求体的 SHA-256：键排序、紧凑分隔符、保留中文原文。"""

    serialized = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


@dataclass
class IdempotencyRecord:
    user_id: int
    method: str
    route: str
    idempotency_key: str
    request_hash: str
    status: str = "processing"
    response_status: int | None = None
    response_body: dict[str, Any] | None = None
    expires_at: datetime | None = None


@dataclass(frozen=True)
class StoredResponse:
    status_code: int
    body: dict[str, Any]


class IdempotencyStore(Protocol):
    async def create(self, record: IdempotencyRecord) -> None: ...

    async def get(self, user_id: int, method: str, route: str, key: str) -> IdempotencyRecord | None: ...

    async def complete(
        self,
        user_id: int,
        method: str,
        route: str,
        key: str,
        *,
        status_code: int,
        body: dict[str, Any],
    ) -> None: ...

    async def release(self, user_id: int, method: str, route: str, key: str) -> None: ...


class InMemoryIdempotencyStore:
    """进程内实现，仅用于无数据库的开发与单元测试。"""

    def __init__(self, *, clock: Callable[[], datetime] | None = None) -> None:
        self._records: dict[tuple[int, str, str, str], IdempotencyRecord] = {}
        self._clock = clock or (lambda: datetime.now(UTC))

    async def create(self, record: IdempotencyRecord) -> None:
        scope = (record.user_id, record.method, record.route, record.idempotency_key)
        if scope in self._records:
            raise ApiError(409, 40901, "相同幂等键的请求正在处理中")
        self._records[scope] = record

    async def get(self, user_id: int, method: str, route: str, key: str) -> IdempotencyRecord | None:
        record = self._records.get((user_id, method, route, key))
        if record is None:
            return None
        if record.expires_at is not None and record.expires_at <= self._clock():
            self._records.pop((user_id, method, route, key), None)
            return None
        return record

    async def complete(
        self,
        user_id: int,
        method: str,
        route: str,
        key: str,
        *,
        status_code: int,
        body: dict[str, Any],
    ) -> None:
        record = self._records.get((user_id, method, route, key))
        if record is None:
            raise ApiError(409, 40901, "幂等记录不存在或已过期")
        record.status = "completed"
        record.response_status = status_code
        record.response_body = body

    async def release(self, user_id: int, method: str, route: str, key: str) -> None:
        self._records.pop((user_id, method, route, key), None)


class SqlAlchemyIdempotencyStore:
    """基于 ``idempotency_records`` 表的持久化实现。"""

    def __init__(self, database: Database) -> None:
        self._database = database

    async def create(self, record: IdempotencyRecord) -> None:
        expires_at = record.expires_at or datetime.now(UTC) + IDEMPOTENCY_TTL
        query = text(
            "INSERT INTO idempotency_records "
            "(user_id, method, route, idempotency_key, request_hash, status, expires_at) "
            "VALUES (:user_id, :method, :route, :key, :request_hash, 'processing', :expires_at)"
        )
        async with self._database.session_factory() as session:
            try:
                # 过期记录不再参与重放，但唯一索引仍会拦截同键插入，先清理过期占位
                await session.execute(
                    text(
                        "DELETE FROM idempotency_records WHERE user_id = :user_id AND method = :method "
                        "AND route = :route AND idempotency_key = :key AND expires_at <= now()"
                    ),
                    {
                        "user_id": record.user_id,
                        "method": record.method,
                        "route": record.route,
                        "key": record.idempotency_key,
                    },
                )
                await session.execute(
                    query,
                    {
                        "user_id": record.user_id,
                        "method": record.method,
                        "route": record.route,
                        "key": record.idempotency_key,
                        "request_hash": record.request_hash,
                        "expires_at": expires_at,
                    },
                )
                await session.commit()
            except IntegrityError as exc:
                await session.rollback()
                constraint = getattr(getattr(exc.orig, "diag", None), "constraint_name", "")
                if constraint == "uq_idempotency_records_scope":
                    raise ApiError(409, 40901, "相同幂等键的请求正在处理中") from exc
                raise

    async def release(self, user_id: int, method: str, route: str, key: str) -> None:
        """失败释放：仅删除仍在 processing 的占位，已完成的幂等响应不受影响。"""

        query = text(
            "DELETE FROM idempotency_records WHERE user_id = :user_id AND method = :method "
            "AND route = :route AND idempotency_key = :key AND status = 'processing'"
        )
        async with self._database.session_factory() as session:
            await session.execute(query, {"user_id": user_id, "method": method, "route": route, "key": key})
            await session.commit()

    async def get(self, user_id: int, method: str, route: str, key: str) -> IdempotencyRecord | None:
        query = text(
            "SELECT user_id, method, route, idempotency_key, request_hash, status, "
            "response_status, response_body, expires_at FROM idempotency_records "
            "WHERE user_id = :user_id AND method = :method AND route = :route "
            "AND idempotency_key = :key AND expires_at > now()"
        )
        async with self._database.session_factory() as session:
            row = (
                (await session.execute(query, {"user_id": user_id, "method": method, "route": route, "key": key}))
                .mappings()
                .one_or_none()
            )
        return IdempotencyRecord(**dict(row)) if row else None

    async def complete(
        self,
        user_id: int,
        method: str,
        route: str,
        key: str,
        *,
        status_code: int,
        body: dict[str, Any],
    ) -> None:
        query = text(
            "UPDATE idempotency_records SET status = 'completed', response_status = :status, "
            "response_body = CAST(:body AS jsonb) WHERE user_id = :user_id AND method = :method "
            "AND route = :route AND idempotency_key = :key"
        )
        async with self._database.session_factory() as session:
            await session.execute(
                query,
                {
                    "user_id": user_id,
                    "method": method,
                    "route": route,
                    "key": key,
                    "status": status_code,
                    "body": json.dumps(body, ensure_ascii=False),
                },
            )
            await session.commit()


class IdempotencyService:
    """按用户、方法、路由、幂等键重放首次响应或拒绝载荷冲突。"""

    def __init__(
        self,
        store: IdempotencyStore,
        *,
        clock: Callable[[], datetime] | None = None,
        ttl: timedelta = IDEMPOTENCY_TTL,
    ) -> None:
        self._store = store
        self._clock = clock or (lambda: datetime.now(UTC))
        self._ttl = ttl

    async def begin(
        self,
        *,
        user_id: int,
        method: str,
        route: str,
        key: str | None,
        payload: Any,
    ) -> StoredResponse | None:
        """返回首次响应（重放）或 None（新请求，已写入 processing 占位）。"""

        valid_key = validate_idempotency_key(key)
        normalized_method = method.upper()
        request_hash = canonical_request_hash(payload)
        existing = await self._store.get(user_id, normalized_method, route, valid_key)
        if existing is not None:
            if existing.request_hash != request_hash:
                raise ApiError(409, 40901, "幂等键已被不同请求使用")
            if (
                existing.status == "completed"
                and existing.response_status is not None
                and existing.response_body is not None
            ):
                return StoredResponse(status_code=existing.response_status, body=existing.response_body)
            raise ApiError(409, 40901, "相同幂等键的请求正在处理中")
        await self._store.create(
            IdempotencyRecord(
                user_id=user_id,
                method=normalized_method,
                route=route,
                idempotency_key=valid_key,
                request_hash=request_hash,
                expires_at=self._clock() + self._ttl,
            )
        )
        return None

    async def complete(
        self,
        *,
        user_id: int,
        method: str,
        route: str,
        key: str | None,
        status_code: int,
        body: dict[str, Any],
    ) -> None:
        valid_key = validate_idempotency_key(key)
        await self._store.complete(
            user_id,
            method.upper(),
            route,
            valid_key,
            status_code=status_code,
            body=body,
        )

    async def release(self, *, user_id: int, method: str, route: str, key: str | None) -> None:
        """业务失败时释放 processing 占位，使同一幂等键可立即重试。"""

        if key is None:
            return
        valid_key = validate_idempotency_key(key)
        await self._store.release(user_id, method.upper(), route, valid_key)
