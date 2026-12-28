"""高成本任务并发计数（P3-12）：分析任务排队/运行中 + 非分析智能体会话 active。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from sqlalchemy import text

from app.db.session import Database

_ACTIVE_QUERY = text(
    "SELECT "
    "(SELECT COUNT(*) FROM async_tasks WHERE requester_id = :user_id "
    "AND task_type <> 'work_analysis' AND status IN ('queued', 'running')) + "
    "(SELECT COUNT(*) FROM agent_sessions WHERE user_id = :user_id AND status = 'active' "
    "AND phase NOT IN ('waiting_craft_confirmation', 'waiting_pricing_inputs', "
    "'confirming', 'reviewing', 'completed', 'failed'))"
)


def build_task_active_counter(database: Database) -> Callable[[int], Awaitable[int]]:
    async def count(user_id: int) -> int:
        async with database.session_factory() as session:
            return int((await session.execute(_ACTIVE_QUERY, {"user_id": user_id})).scalar_one())

    return count
