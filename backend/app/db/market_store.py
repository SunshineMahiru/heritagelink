"""市场与定价 PostgreSQL 存储（P3-09），复用作品存储读取与图片查询。"""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import text

from app.core.errors import ApiError
from app.db.session import Database
from app.db.works_store import SqlAlchemyWorksStore
from app.services.market import (
    BuyerProfileRecord,
    MarketMatchRecord,
    PricingConfirmationRecord,
    PricingSuggestionRecord,
    SeedRecord,
)
from app.services.works import WorkImageRecord, WorkRecord


def _seed_from_row(row: Mapping[str, Any]) -> SeedRecord:
    return SeedRecord(**dict(row))


def _pricing_from_row(row: Mapping[str, Any]) -> PricingSuggestionRecord:
    data = dict(row)
    data["factors"] = list(data.get("factors") or [])
    data["input_snapshot"] = dict(data.get("input_snapshot") or {})
    return PricingSuggestionRecord(**data)


class SqlAlchemyMarketStore:
    def __init__(self, database: Database) -> None:
        self._database = database
        self._works = SqlAlchemyWorksStore(database)

    async def seed_records(
        self, *, craft_type: str, sub_type: str | None, style_tag: str | None, since: date | None
    ) -> list[SeedRecord]:
        where = ["craft_type = :craft_type"]
        params: dict[str, Any] = {"craft_type": craft_type}
        if sub_type is not None:
            where.append("sub_type = :sub_type")
            params["sub_type"] = sub_type
        if style_tag is not None:
            where.append("style_tag = :style_tag")
            params["style_tag"] = style_tag
        if since is not None:
            where.append("collected_at >= :since")
            params["since"] = since
        query = text(
            "SELECT craft_type, sub_type, style_tag, price_min, price_max, channel, source_url, "
            "collected_at, data_deadline, price_basis FROM market_seed_data WHERE "
            + " AND ".join(where)
            + " ORDER BY id ASC"
        )
        async with self._database.session_factory() as session:
            rows = (await session.execute(query, params)).mappings().all()
        return [_seed_from_row(row) for row in rows]

    async def get_work(self, work_id: int) -> WorkRecord | None:
        return await self._works.get_work(work_id)

    async def images_for_work(self, work_id: int) -> list[WorkImageRecord]:
        return await self._works.images_for_work(work_id)

    async def analysis_complexity(self, work_id: int) -> tuple[bool, Decimal | None]:
        query = text("SELECT id, complexity_score FROM work_analysis WHERE work_id = :work_id")
        async with self._database.session_factory() as session:
            row = (await session.execute(query, {"work_id": work_id})).mappings().one_or_none()
        if row is None:
            return False, None
        return True, row["complexity_score"]

    async def list_matches(
        self, *, work_id: int, status: str | None, min_score: Decimal | None, page: int, page_size: int
    ) -> tuple[list[MarketMatchRecord], int]:
        where = ["m.work_id = :work_id"]
        params: dict[str, Any] = {"work_id": work_id, "limit": page_size, "offset": (page - 1) * page_size}
        if status is not None:
            where.append("m.status = :status")
            params["status"] = status
        if min_score is not None:
            where.append("m.match_score >= :min_score")
            params["min_score"] = min_score
        clause = " AND ".join(where)
        base = (
            "FROM market_matches m JOIN buyer_profiles bp ON bp.id = m.buyer_id JOIN users u ON u.id = bp.user_id "
            f"WHERE {clause}"
        )
        count_query = text(f"SELECT COUNT(*) {base}")
        data_query = text(
            "SELECT m.id AS match_id, m.work_id, m.buyer_id, COALESCE(bp.company_name, u.username) AS display_name, "
            "bp.buyer_type, bp.company_name, bp.interested_crafts, m.match_score, m.match_reason, m.status, "
            f"m.created_at, m.updated_at, m.data_deadline {base} ORDER BY m.match_score DESC, m.id DESC "
            "LIMIT :limit OFFSET :offset"
        )
        async with self._database.session_factory() as session:
            total = int((await session.execute(count_query, params)).scalar_one())
            rows = (await session.execute(data_query, params)).mappings().all()
        return [MarketMatchRecord(**dict(row)) for row in rows], total

    async def list_buyers(self) -> list[BuyerProfileRecord]:
        query = text(
            "SELECT id AS buyer_id, buyer_type, company_name, interested_crafts, budget_min, budget_max "
            "FROM buyer_profiles ORDER BY id ASC"
        )
        async with self._database.session_factory() as session:
            rows = (await session.execute(query)).mappings().all()
        return [
            BuyerProfileRecord(
                buyer_id=int(row["buyer_id"]),
                buyer_type=str(row["buyer_type"]),
                company_name=row["company_name"],
                interested_crafts=list(row["interested_crafts"] or []),
                budget_min=row["budget_min"],
                budget_max=row["budget_max"],
            )
            for row in rows
        ]

    async def upsert_matches(
        self, *, work_id: int, entries: list[dict[str, Any]], algorithm_version: str, data_deadline: date
    ) -> list[int]:
        if not entries:
            return []
        query = text(
            "INSERT INTO market_matches "
            "(work_id, buyer_id, match_score, match_reason, algorithm_version, data_deadline, status) "
            "VALUES (:work_id, :buyer_id, :match_score, :match_reason, :algorithm_version, :data_deadline, 'pending') "
            "ON CONFLICT (work_id, buyer_id) DO UPDATE SET "
            "match_score = EXCLUDED.match_score, match_reason = EXCLUDED.match_reason, "
            "algorithm_version = EXCLUDED.algorithm_version, data_deadline = EXCLUDED.data_deadline, "
            "updated_at = now() RETURNING id"
        )
        ids: list[int] = []
        async with self._database.session_factory() as session:
            for entry in entries:
                row = (
                    await session.execute(
                        query,
                        {
                            "work_id": work_id,
                            "buyer_id": entry["buyer_id"],
                            "match_score": entry["match_score"],
                            "match_reason": entry["match_reason"],
                            "algorithm_version": algorithm_version,
                            "data_deadline": data_deadline,
                        },
                    )
                ).scalar_one()
                ids.append(int(row))
            await session.commit()
        return ids

    async def latest_pricing_confirmation(self, work_id: int) -> PricingConfirmationRecord | None:
        query = text(
            "SELECT id, pricing_id, work_id, price_min, price_max, currency, note, confirmed_by, confirmed_at "
            "FROM pricing_confirmations WHERE work_id = :work_id ORDER BY confirmed_at DESC, id DESC LIMIT 1"
        )
        async with self._database.session_factory() as session:
            row = (await session.execute(query, {"work_id": work_id})).mappings().one_or_none()
        return PricingConfirmationRecord(**dict(row)) if row else None

    async def save_pricing(self, record: PricingSuggestionRecord) -> PricingSuggestionRecord:
        query = text(
            "INSERT INTO pricing_suggestions (work_id, requested_by, material_cost, hours_spent, hourly_rate, "
            "complexity_score, suggested_min, suggested_max, suggested_price, pricing_logic, factors, "
            "input_snapshot, formula_version, data_deadline, disclaimer) VALUES ("
            ":work_id, :requested_by, :material_cost, :hours_spent, :hourly_rate, :complexity_score, "
            ":suggested_min, :suggested_max, :suggested_price, :pricing_logic, CAST(:factors AS jsonb), "
            "CAST(:input_snapshot AS jsonb), :formula_version, :data_deadline, :disclaimer) "
            "RETURNING id, created_at"
        )
        async with self._database.session_factory() as session:
            row = (
                (
                    await session.execute(
                        query,
                        {
                            "work_id": record.work_id,
                            "requested_by": record.requested_by,
                            "material_cost": record.material_cost,
                            "hours_spent": record.hours_spent,
                            "hourly_rate": record.hourly_rate,
                            "complexity_score": record.complexity_score,
                            "suggested_min": record.suggested_min,
                            "suggested_max": record.suggested_max,
                            "suggested_price": record.suggested_price,
                            "pricing_logic": record.pricing_logic,
                            "factors": json.dumps(record.factors, ensure_ascii=False),
                            "input_snapshot": json.dumps(record.input_snapshot, ensure_ascii=False, default=str),
                            "formula_version": record.formula_version,
                            "data_deadline": record.data_deadline,
                            "disclaimer": record.disclaimer,
                        },
                    )
                )
                .mappings()
                .one()
            )
            await session.commit()
        return PricingSuggestionRecord(
            **{
                **record.__dict__,
                "id": int(row["id"]),
                "created_at": row["created_at"],
            }
        )

    async def get_pricing(self, pricing_id: int) -> PricingSuggestionRecord | None:
        query = text(
            "SELECT id, work_id, requested_by, material_cost, hours_spent, hourly_rate, complexity_score, "
            "suggested_min, suggested_max, suggested_price, pricing_logic, factors, input_snapshot, "
            "formula_version, data_deadline, disclaimer, created_at FROM pricing_suggestions WHERE id = :pricing_id"
        )
        async with self._database.session_factory() as session:
            row = (await session.execute(query, {"pricing_id": pricing_id})).mappings().one_or_none()
        return _pricing_from_row(row) if row else None

    async def confirm_pricing(
        self,
        *,
        pricing: PricingSuggestionRecord,
        price_min: Decimal,
        price_max: Decimal,
        note: str | None,
        confirmed_by: int,
        expected_status: str,
        now: datetime,
    ) -> tuple[PricingConfirmationRecord, WorkRecord]:
        update_query = text(
            "UPDATE works SET status = 'matched', price_min = :price_min, price_max = :price_max, "
            "price = :price, version = version + 1 WHERE id = :work_id AND status = :expected_status "
            "AND deleted_at IS NULL RETURNING id"
        )
        insert_query = text(
            "INSERT INTO pricing_confirmations (pricing_id, work_id, price_min, price_max, currency, note, "
            "confirmed_by) VALUES (:pricing_id, :work_id, :price_min, :price_max, 'CNY', :note, :confirmed_by) "
            "RETURNING id, pricing_id, work_id, price_min, price_max, currency, note, confirmed_by, confirmed_at"
        )
        async with self._database.session_factory() as session:
            updated = (
                await session.execute(
                    update_query,
                    {
                        "work_id": pricing.work_id,
                        "expected_status": expected_status,
                        "price_min": price_min,
                        "price_max": price_max,
                        "price": pricing.suggested_price,
                    },
                )
            ).scalar_one_or_none()
            if updated is None:
                await session.rollback()
                raise ApiError(409, 40903, "作品当前状态不允许确认定价")
            confirmation_row = (
                (
                    await session.execute(
                        insert_query,
                        {
                            "pricing_id": pricing.id,
                            "work_id": pricing.work_id,
                            "price_min": price_min,
                            "price_max": price_max,
                            "note": note,
                            "confirmed_by": confirmed_by,
                        },
                    )
                )
                .mappings()
                .one()
            )
            await session.commit()
        confirmation = PricingConfirmationRecord(**dict(confirmation_row))
        work = await self._works.get_work(pricing.work_id)
        assert work is not None
        return confirmation, work
