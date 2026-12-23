"""集成测试夹具：真实 PostgreSQL（pgserver + pgvector）与真实 Redis。"""

from __future__ import annotations

import asyncio
import os
import pathlib
import subprocess
import sys
import tempfile

import pytest

BACKEND_DIR = pathlib.Path(__file__).resolve().parents[2]

if sys.platform == "win32":
    # psycopg 异步连接不支持 Windows ProactorEventLoop
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

if sys.platform == "win32":
    # psycopg 异步连接不支持 Windows ProactorEventLoop
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
TRUNCATE_SQL = """
TRUNCATE TABLE
    users, inheritor_profiles, buyer_profiles, works, work_images, knowledge_docs,
    market_matches, favorites, follows, custom_requirements, connection_intentions,
    browsing_history, agent_sessions, agent_tool_calls, notifications, market_seed_data,
    market_snapshots, certification_applications, certification_materials,
    pricing_suggestions, pricing_confirmations, copy_drafts, publish_records,
    intention_replies, custom_request_matches, async_tasks, work_analysis,
    async_task_attempts, agent_messages, agent_confirmations, auth_sessions,
    verification_challenges, idempotency_records, review_records
RESTART IDENTITY CASCADE
"""


@pytest.fixture(scope="session")
def pg_server():
    external = os.environ.get("TEST_DATABASE_URL")
    if external:
        yield external
        return
    pgserver = pytest.importorskip("pgserver", reason="未安装 pgserver，无法启动本地 PostgreSQL")
    data_dir = pathlib.Path(tempfile.mkdtemp(prefix="heritagelink_pg_"))
    server = pgserver.get_server(str(data_dir), cleanup_mode="delete")
    uri = server.get_uri()
    env = os.environ.copy()
    env["DATABASE_URL"] = "postgresql+psycopg://" + uri.split("://", 1)[1]
    env["APP_ENV"] = "test"
    env.setdefault("JWT_SECRET_KEY", "test-secret-key")
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=BACKEND_DIR,
        env=env,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(f"测试数据库迁移失败：{result.stdout}\n{result.stderr}")
    yield uri


@pytest.fixture
def clean_db(pg_server):
    import psycopg

    with psycopg.connect(pg_server, autocommit=True) as connection:
        connection.execute(TRUNCATE_SQL)
    yield pg_server


@pytest.fixture(scope="session")
def redis_url():
    candidates = [
        os.environ.get("TEST_REDIS_URL"),
        "redis://127.0.0.1:56379/15",
        "redis://127.0.0.1:6379/15",
    ]
    import redis

    for url in candidates:
        if not url:
            continue
        try:
            client = redis.Redis.from_url(url)
            client.ping()
            client.close()
        except Exception:  # noqa: BLE001
            continue
        yield url
        return
    pytest.skip("本地 Redis 不可用（设置 TEST_REDIS_URL 或启动 6379/56379）")


@pytest.fixture
def clean_redis(redis_url):
    import redis

    client = redis.Redis.from_url(redis_url)
    client.flushdb()
    client.close()
    yield redis_url
