"""P4-16 真实 Docker 故障注入执行器（2026-12-26）。

在隔离的 Docker Compose 项目 ``hl-p4-16`` 中运行真实 PostgreSQL16+pgvector、真实 Redis、
真实后端镜像与真实 Worker 镜像，按 README 场景执行：
FI-01 Worker 强制终止与租约恢复；FI-02 Redis 停写/不可用与数据库轮询补投；
FI-03 重复投递只执行一次；FI-04 可重试错误到上限死信与永久错误不重试；
FI-09 数据库不可用期间存活/就绪探针与恢复；WebSocket 断线重连事件补发与票据一次性。

用法（在仓库根目录，使用 backend/.venv 的 Python）：
    backend/.venv/Scripts/python.exe tests/fault_injection/real_docker/run_p4_16.py

前置镜像（由仓库 Dockerfile 构建）：
    docker build -f deploy/docker/worker.Dockerfile -t heritagelink-worker:fi .
    docker build -f deploy/docker/backend.Dockerfile -t heritagelink-backend:fi .
"""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
import os
import shutil
import subprocess
import sys
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[3]
HERE = Path(__file__).resolve().parent
COMPOSE_FILE = HERE / "docker-compose.p4-16.yml"
PROJECT = "hl-p4-16"
EVIDENCE_DIR = REPO_ROOT / "model" / "artifacts" / "p4_16_2026-12-26"
sys.path.insert(0, str(REPO_ROOT / "backend"))

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

import httpx  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.core.config import Settings  # noqa: E402
from app.core.security import create_access_token  # noqa: E402
from app.db.session import Database  # noqa: E402
from app.db.task_store import SqlAlchemyTaskStore  # noqa: E402
from app.services.tasks import TaskService  # noqa: E402
from app.services.ws_events import RedisEventBus, WsEventPublisher  # noqa: E402
from app.worker.runner import RedisStreamTaskQueue  # noqa: E402

try:
    from websockets.asyncio.client import connect as ws_connect
except Exception:  # pragma: no cover - 兼容旧版 websockets
    from websockets import connect as ws_connect  # type: ignore

DB_URL = "postgresql+psycopg://heritagelink:heritagelink_p4_16@127.0.0.1:15432/heritagelink"
REDIS_URL = "redis://127.0.0.1:16379/0"
API_BASE = "http://127.0.0.1:18000"
JWT_SECRET = "p4-16-jwt-secret"
STREAM = "heritagelink:tasks"
GROUP = "heritagelink-workers"


def docker_bin() -> str:
    candidates = [
        os.environ.get("DOCKER_BIN"),
        shutil.which("docker"),
        r"C:/Program Files/Docker/Docker/resources/bin/docker.exe",
    ]
    for item in candidates:
        if item and Path(item).exists() or (item and shutil.which(item)):
            return str(item)
    raise RuntimeError("未找到 docker 可执行文件")


DOCKER = docker_bin()


def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def run_cmd(cmd: list[str], *, timeout: float = 120, check: bool = False) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "P4_16_HARNESS_DIR": str(HERE), "PYTHONIOENCODING": "utf-8"}
    result = subprocess.run(
        cmd,
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    if check and result.returncode != 0:
        raise RuntimeError(f"命令失败({result.returncode}): {' '.join(cmd)}\n{result.stdout}\n{result.stderr}")
    return result


def compose(*args: str, timeout: float = 120, check: bool = True) -> subprocess.CompletedProcess[str]:
    return run_cmd(
        [DOCKER, "compose", "-p", PROJECT, "-f", str(COMPOSE_FILE), *args],
        timeout=timeout,
        check=check,
    )


def docker(*args: str, timeout: float = 60, check: bool = True) -> subprocess.CompletedProcess[str]:
    return run_cmd([DOCKER, *args], timeout=timeout, check=check)


async def wait_until(condition, *, timeout: float, interval: float = 0.4, label: str = ""):
    started = time.monotonic()
    last_exc: Exception | None = None
    while time.monotonic() - started < timeout:
        try:
            value = condition()
            if inspect.isawaitable(value):
                value = await value
            if value:
                return value
        except Exception as exc:  # noqa: BLE001 - 轮询期间允许依赖切换导致的临时异常
            last_exc = exc
        await asyncio.sleep(interval)
    raise TimeoutError(f"等待超时（{label}，{timeout}s，最后异常：{last_exc!r}）")


class Runner:
    def __init__(self) -> None:
        self.host_db = Database(DB_URL)
        self.task_store = SqlAlchemyTaskStore(self.host_db)
        self.task_service = TaskService(self.task_store)
        self.redis_config = Settings(
            _env_file=None,
            app_env="development",
            app_base_url=API_BASE,
            database_url=DB_URL,
            redis_url=REDIS_URL,
            jwt_secret_key=JWT_SECRET,
        )
        self.user_id = 0
        self.session_id = 0
        self.access_token = ""
        self.scenarios: list[dict[str, Any]] = []
        self.started_at = now_iso()

    # ------------------------------------------------------------------ SQL 辅助
    async def query(self, sql: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        async with self.host_db.session_factory() as session:
            rows = (await session.execute(text(sql), params or {})).mappings().all()
        return [dict(row) for row in rows]

    async def execute(self, sql: str, params: dict[str, Any] | None = None) -> None:
        async with self.host_db.session_factory() as session:
            await session.execute(text(sql), params or {})
            await session.commit()

    def jsonable(self, value: Any) -> Any:
        if isinstance(value, datetime):
            return value.isoformat()
        if isinstance(value, dict):
            return {k: self.jsonable(v) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [self.jsonable(v) for v in value]
        if isinstance(value, uuid.UUID):
            return str(value)
        return value

    async def task_row(self, task_id: int) -> dict[str, Any] | None:
        rows = await self.query(
            "SELECT id, task_type, status, requester_id, payload, attempt_count, max_attempts, "
            "available_at, lease_expires_at, heartbeat_at, worker_id, error_code, error_message, "
            "started_at, finished_at, version, created_at, updated_at FROM async_tasks WHERE id = :id",
            {"id": task_id},
        )
        return self.jsonable(rows[0]) if rows else None

    async def attempts(self, task_id: int) -> list[dict[str, Any]]:
        rows = await self.query(
            "SELECT attempt_no, worker_id, status, error_code, error_message, started_at, finished_at "
            "FROM async_task_attempts WHERE task_id = :id ORDER BY attempt_no",
            {"id": task_id},
        )
        return self.jsonable(rows)

    async def probe_log(self, task_id: int) -> list[dict[str, Any]]:
        rows = await self.query(
            "SELECT id, task_id, attempt, worker_id, event, payload, created_at FROM fi_probe_log "
            "WHERE task_id = :id ORDER BY id",
            {"id": task_id},
        )
        return self.jsonable(rows)

    async def wait_task(self, task_id: int, statuses: set[str], *, timeout: float) -> dict[str, Any]:
        async def check():
            row = await self.task_row(task_id)
            if row and row["status"] in statuses:
                return row
            return None

        return await wait_until(check, timeout=timeout, label=f"task {task_id} -> {statuses}")

    async def submit(self, task_type: str, payload: dict[str, Any], *, max_attempts: int = 3, publish: bool = True):
        task = await self.task_service.submit(
            requester_id=self.user_id,
            task_type=task_type,
            payload=payload,
            resource_type="p4_16_probe",
            resource_id=1,
            idempotency_key=None,
            max_attempts=max_attempts,
        )
        published = False
        if publish:
            queue = RedisStreamTaskQueue(REDIS_URL)
            try:
                await queue.publish(task.id)
                published = True
            finally:
                await queue.close()
        return task.id, published

    def container_status(self, service: str) -> dict[str, Any]:
        cid = compose("ps", "-a", "-q", service).stdout.strip()
        if not cid:
            return {"service": service, "container_id": "", "state": "not_created"}
        fmt = "{{.State.Status}}|{{if .State.Health}}{{.State.Health.Status}}{{end}}|{{.RestartCount}}|{{.Created}}"
        out = docker("inspect", "-f", fmt, cid).stdout.strip()
        parts = out.split("|")
        return {
            "service": service,
            "container_id": cid[:12],
            "state": parts[0] if parts else "",
            "health": parts[1] if len(parts) > 1 else "",
            "restart_count": parts[2] if len(parts) > 2 else "",
        }

    async def health(self) -> dict[str, Any]:
        async with httpx.AsyncClient(base_url=API_BASE, timeout=5, trust_env=False) as client:
            live = await client.get("/health/live")
            ready = await client.get("/health/ready")
        return {
            "live_status": live.status_code,
            "live_body": live.json(),
            "ready_status": ready.status_code,
            "ready_body": ready.json(),
        }

    def save_logs(self, name: str, services: tuple[str, ...] = ("backend", "worker")) -> str:
        lines: list[str] = []
        for service in services:
            result = compose("logs", "--no-color", "--timestamps", service, check=False)
            lines.append(f"===== {service} logs (captured {now_iso()}) =====")
            lines.append((result.stdout or "") + (result.stderr or ""))
        path = EVIDENCE_DIR / "logs" / f"{name}.log"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(lines), encoding="utf-8")
        return str(path.relative_to(REPO_ROOT))

    async def seed(self) -> None:
        sid = str(uuid.uuid4())
        family = str(uuid.uuid4())
        refresh_hash = hashlib.sha256(os.urandom(24)).hexdigest()
        async with self.host_db.session_factory() as session:
            user_id = (
                await session.execute(
                    text(
                        "INSERT INTO users (username, email, password_hash, role, is_active, is_verified, token_version) "
                        "VALUES ('p4_16_user', 'p4_16_probe@example.invalid', 'probe-not-login-hash', 'inheritor', TRUE, TRUE, 0) "
                        "RETURNING id"
                    )
                )
            ).scalar_one()
            await session.execute(
                text(
                    "INSERT INTO auth_sessions (sid, user_id, refresh_token_hash, token_family_id, expires_at, absolute_expires_at) "
                    "VALUES (CAST(:sid AS uuid), :user_id, :refresh_hash, CAST(:family AS uuid), "
                    "now() + interval '1 day', now() + interval '7 days')"
                ),
                {"sid": sid, "user_id": int(user_id), "refresh_hash": refresh_hash, "family": family},
            )
            session_id = (
                await session.execute(
                    text(
                        "INSERT INTO agent_sessions (user_id, session_type, status, phase, current_step, progress, context, prompt_version) "
                        "VALUES (:user_id, 'chat', 'active', 'analyzing', 'P4-16 断线重连测试', 0.2, '{}'::jsonb, 'v0.3') "
                        "RETURNING id"
                    ),
                    {"user_id": int(user_id)},
                )
            ).scalar_one()
            await session.commit()
        self.user_id = int(user_id)
        self.session_id = int(session_id)
        token = create_access_token(
            self.redis_config,
            user_id=self.user_id,
            sid=sid,
            role="inheritor",
            token_version=0,
        )
        self.access_token = token.token

    # ------------------------------------------------------------------ 场景
    async def scenario_fi01_worker_kill(self) -> None:
        started = now_iso()
        task_id, published = await self.submit("fi_probe", {"tag": "fi01-worker-kill", "sleep": 6})
        await wait_until(
            lambda: self._probe_started(task_id),
            timeout=20,
            label="fi01 handler started",
        )
        running = await self.task_row(task_id)
        killed = compose("kill", "worker", check=False)
        killed_at = now_iso()
        after_kill = await self.task_row(task_id)
        worker_after_kill = self.container_status("worker")
        # 立刻重启 Worker：首次恢复扫描在租约未过期时不会抢回任务，等待真实租约到期后恢复。
        compose("up", "-d", "worker")
        restarted_at = now_iso()
        succeeded = await self.wait_task(task_id, {"succeeded", "failed"}, timeout=110)
        result = {
            "scenario": "FI-01 Worker 强制终止与租约到期恢复",
            "started_at": started,
            "task_id": task_id,
            "published": published,
            "claimed_running": running,
            "docker_kill_exit": killed.returncode,
            "killed_at": killed_at,
            "task_after_kill": after_kill,
            "worker_container_after_kill": worker_after_kill,
            "worker_restarted_at": restarted_at,
            "final_task": succeeded,
            "attempts": await self.attempts(task_id),
            "probe_log": await self.probe_log(task_id),
        }
        self.scenarios.append(result)

    async def _probe_started(self, task_id: int) -> bool:
        rows = await self.query(
            "SELECT 1 FROM fi_probe_log WHERE task_id = :id AND event = 'started' LIMIT 1", {"id": task_id}
        )
        return bool(rows)

    async def scenario_fi03_duplicate_delivery(self) -> None:
        from redis.asyncio import Redis

        started = now_iso()
        task_id, _ = await self.submit("fi_probe", {"tag": "fi03-duplicate", "sleep": 0.5}, publish=False)
        queue = RedisStreamTaskQueue(REDIS_URL)
        try:
            msg1 = await queue.publish(task_id)
            msg2 = await queue.publish(task_id)
        finally:
            await queue.close()
        succeeded = await self.wait_task(task_id, {"succeeded"}, timeout=20)
        await asyncio.sleep(2.5)
        redis = Redis.from_url(REDIS_URL, decode_responses=True)
        try:
            stream_len = await redis.xlen(STREAM)
            pending = await redis.xpending(STREAM, GROUP)
            pending_count = int(pending.get("pending", 0)) if isinstance(pending, dict) else 0
        finally:
            await redis.aclose()
        self.scenarios.append(
            {
                "scenario": "FI-03 同一任务重复投递至 Redis Streams 只执行一次并安全 ACK",
                "started_at": started,
                "task_id": task_id,
                "redis_message_ids": [msg1, msg2],
                "final_task": succeeded,
                "attempts": await self.attempts(task_id),
                "probe_log": await self.probe_log(task_id),
                "redis_stream_length": stream_len,
                "redis_pending_count": pending_count,
            }
        )

    async def scenario_fi04_retry_and_dead_letter(self) -> None:
        started = now_iso()
        retry_id, _ = await self.submit("fi_retry", {"tag": "fi04-retry"}, max_attempts=2)
        retry_final = await self.wait_task(retry_id, {"failed", "succeeded"}, timeout=25)
        perm_id, _ = await self.submit("fi_perm", {"tag": "fi04-permanent"}, max_attempts=3)
        perm_final = await self.wait_task(perm_id, {"failed", "succeeded"}, timeout=15)
        self.scenarios.append(
            {
                "scenario": "FI-04 可重试错误退避至上限转 failed 死信 / 永久错误不重试",
                "started_at": started,
                "retry": {
                    "task_id": retry_id,
                    "final_task": retry_final,
                    "attempts": await self.attempts(retry_id),
                    "probe_log": await self.probe_log(retry_id),
                },
                "permanent": {
                    "task_id": perm_id,
                    "final_task": perm_final,
                    "attempts": await self.attempts(perm_id),
                    "probe_log": await self.probe_log(perm_id),
                },
            }
        )

    async def scenario_fi02_redis_write_stop_and_outage(self) -> None:
        from redis.asyncio import Redis

        started = now_iso()
        # (1) Redis 停写：CONFIG SET min-replicas-to-write 1 使写入返回 NOREPLICAS/MISCONF，读仍正常
        compose("exec", "-T", "redis", "redis-cli", "CONFIG", "SET", "min-replicas-to-write", "1")
        write_task_id, _ = await self.submit("fi_probe", {"tag": "fi02-redis-write-stop", "sleep": 0.2}, publish=False)
        write_error = None
        queue = RedisStreamTaskQueue(REDIS_URL)
        try:
            await queue.publish(write_task_id)
        except Exception as exc:  # noqa: BLE001
            write_error = f"{type(exc).__name__}: {str(exc)[:200]}"
        finally:
            await queue.close()
        queued_during_write_stop = await self.task_row(write_task_id)
        compose("exec", "-T", "redis", "redis-cli", "CONFIG", "SET", "min-replicas-to-write", "0")
        # Worker 经数据库轮询认领该任务（未依赖 Redis 入队成功）
        write_task_final = await self.wait_task(write_task_id, {"succeeded"}, timeout=20)

        # (2) Redis 完全不可用：Worker 保持运行，停 Redis；创建任务并尝试入队失败（任务保留 queued）；
        #     Worker 经 PostgreSQL 轮询补投成功，期间容器保持 running、不退出。
        compose("stop", "redis")
        await wait_until(
            lambda: self._container_state("redis") in {"exited", "dead"},
            timeout=20,
            label="redis stopped",
        )
        redis_state_down = self.container_status("redis")
        health_redis_down = await self.health()
        outage_task_id, _ = await self.submit("fi_probe", {"tag": "fi02-redis-outage", "sleep": 0.2}, publish=False)
        outage_error = None
        queue = RedisStreamTaskQueue(REDIS_URL)
        try:
            await queue.publish(outage_task_id)
        except Exception as exc:  # noqa: BLE001
            outage_error = f"{type(exc).__name__}: {str(exc)[:200]}"
        finally:
            await queue.close()
        queued_during_outage = await self.task_row(outage_task_id)
        worker_state_before = self.container_status("worker")
        outage_task_final = await self.wait_task(outage_task_id, {"succeeded"}, timeout=30)
        worker_state_after = self.container_status("worker")
        await asyncio.sleep(2.5)
        logs_during_outage = compose("logs", "--no-color", "--tail", "40", "worker", check=False).stdout
        redis_state_still_down = self.container_status("redis")
        compose("start", "redis")
        await wait_until(
            lambda: self._container_healthy("redis"), timeout=20, label="redis healthy after start"
        )
        resumed_task_id, resumed_published = await self.submit(
            "fi_probe", {"tag": "fi02-after-redis-recovered", "sleep": 0.2}
        )
        resumed_final = await self.wait_task(resumed_task_id, {"succeeded"}, timeout=25)
        await asyncio.sleep(1.5)
        redis = Redis.from_url(REDIS_URL, decode_responses=True)
        try:
            pending = await redis.xpending(STREAM, GROUP)
            pending_count = int(pending.get("pending", 0)) if isinstance(pending, dict) else 0
        finally:
            await redis.aclose()
        self.scenarios.append(
            {
                "scenario": "FI-02 Redis 停写/不可用：入队失败任务保持 queued，运行中的 Worker 经 PostgreSQL 轮询补投并在 Redis 恢复后继续消费",
                "started_at": started,
                "redis_write_stop": {
                    "publish_error": write_error,
                    "task_while_write_stopped": queued_during_write_stop,
                    "final_task": write_task_final,
                    "attempts": await self.attempts(write_task_id),
                    "probe_log": await self.probe_log(write_task_id),
                },
                "redis_outage": {
                    "health_while_redis_down": health_redis_down,
                    "redis_state_when_down": redis_state_down,
                    "publish_error": outage_error,
                    "task_after_publish_failure": queued_during_outage,
                    "final_task": outage_task_final,
                    "attempts": await self.attempts(outage_task_id),
                    "probe_log": await self.probe_log(outage_task_id),
                    "worker_container_before": worker_state_before,
                    "worker_container_after": worker_state_after,
                    "redis_state_still_down_during_recovery": redis_state_still_down,
                    "worker_log_tail": logs_during_outage[-2500:],
                    "worker_loop_error_logged": "worker_loop_error" in logs_during_outage,
                },
                "after_redis_recovered": {
                    "task_id": resumed_task_id,
                    "published": resumed_published,
                    "final_task": resumed_final,
                    "redis_pending_count": pending_count,
                },
            }
        )

    def _container_state(self, service: str) -> str:
        return str(self.container_status(service).get("state", ""))

    async def _container_healthy(self, service: str) -> bool:
        info = self.container_status(service)
        return info.get("state") == "running" and info.get("health") in {"healthy", ""}

    async def scenario_fi09_database_outage(self) -> None:
        started = now_iso()
        compose("stop", "postgres")
        await asyncio.sleep(2)
        health_db_down = await self.health()
        await asyncio.sleep(3)
        worker_state = self.container_status("worker")
        backend_state = self.container_status("backend")
        try:
            logs_worker = compose("logs", "--no-color", "--tail", "30", "worker", check=False).stdout[-2000:]
        except Exception as exc:  # noqa: BLE001
            logs_worker = f"<logs failed: {exc}>"
        try:
            logs_backend = compose("logs", "--no-color", "--tail", "20", "backend", check=False).stdout[-1200:]
        except Exception as exc:  # noqa: BLE001
            logs_backend = f"<logs failed: {exc}>"
        compose("start", "postgres")
        await wait_until(lambda: self._container_healthy("postgres"), timeout=30, label="postgres healthy after start")
        async def ready_ok():
            state = await self.health()
            return state if state["ready_status"] == 200 else None

        health_recovered = await wait_until(ready_ok, timeout=30, label="backend ready after postgres start")
        task_id, published = await self.submit("fi_probe", {"tag": "fi09-after-db-recovered", "sleep": 0.2})
        final_task = await self.wait_task(task_id, {"succeeded"}, timeout=25)
        self.scenarios.append(
            {
                "scenario": "FI-09 数据库不可用：存活探针 200 / 就绪探针 503，进程不崩溃；恢复后可继续处理任务",
                "started_at": started,
                "health_while_db_down": health_db_down,
                "worker_container_while_db_down": worker_state,
                "backend_container_while_db_down": backend_state,
                "worker_log_tail": logs_worker,
                "backend_log_tail": logs_backend,
                "health_after_recovery": health_recovered,
                "recovered_task": {
                    "task_id": task_id,
                    "published": published,
                    "final_task": final_task,
                    "attempts": await self.attempts(task_id),
                    "probe_log": await self.probe_log(task_id),
                },
            }
        )

    async def create_ticket(self, resource_id: int) -> dict[str, Any]:
        async with httpx.AsyncClient(base_url=API_BASE, timeout=10, trust_env=False) as client:
            response = await client.post(
                "/api/v1/ws/tickets",
                headers={"Authorization": f"Bearer {self.access_token}"},
                json={"channel_type": "agent_session", "resource_id": resource_id},
            )
        return {"status": response.status_code, "body": response.json()}

    async def receive_events(self, url: str, count: int, timeout: float = 8.0) -> list[dict[str, Any]]:
        events: list[dict[str, Any]] = []
        async with ws_connect(url, open_timeout=10) as ws:
            for _ in range(count):
                raw = await asyncio.wait_for(ws.recv(), timeout=timeout)
                events.append(json.loads(raw))
        return events

    async def scenario_ws_reconnect(self) -> None:
        started = now_iso()
        publisher = WsEventPublisher(RedisEventBus(REDIS_URL))
        e1 = await publisher.progress(
            session_id=self.session_id,
            task_id=None,
            status="active",
            phase="analyzing",
            current_step="P4-16 事件一",
            progress=0.3,
        )
        e2 = await publisher.progress(
            session_id=self.session_id,
            task_id=None,
            status="active",
            phase="analyzing",
            current_step="P4-16 事件二",
            progress=0.5,
        )
        ticket1 = await self.create_ticket(self.session_id)
        assert ticket1["status"] == 200, ticket1
        t1 = ticket1["body"]["data"]["ticket"]
        first_url = f"ws://127.0.0.1:18000/api/v1/ws/agent/{self.session_id}?ticket={t1}&after_sequence=0"
        first_events = await self.receive_events(first_url, 2)

        # 连接关闭（模拟断线）后产生事件三，再用新票据从 after_sequence=2 重连补发
        e3 = await publisher.progress(
            session_id=self.session_id,
            task_id=None,
            status="active",
            phase="searching",
            current_step="P4-16 断线期间事件三",
            progress=0.8,
        )
        ticket2 = await self.create_ticket(self.session_id)
        assert ticket2["status"] == 200, ticket2
        t2 = ticket2["body"]["data"]["ticket"]
        resume_url = f"ws://127.0.0.1:18000/api/v1/ws/agent/{self.session_id}?ticket={t2}&after_sequence=2"
        resumed_events = await self.receive_events(resume_url, 1)

        # 票据一次性：重复使用同一票据应被 4401 拒绝
        reuse_url = f"ws://127.0.0.1:18000/api/v1/ws/agent/{self.session_id}?ticket={t2}&after_sequence=0"
        reuse_result: dict[str, Any] = {}
        try:
            async with ws_connect(reuse_url, open_timeout=10) as ws:
                try:
                    await asyncio.wait_for(ws.recv(), timeout=3)
                    reuse_result = {"rejected": False, "detail": "unexpected_frame"}
                except Exception as exc:  # noqa: BLE001
                    reuse_result = {
                        "rejected": True,
                        "close_code": getattr(exc, "code", None) or ws.close_code,
                        "error": type(exc).__name__,
                    }
        except Exception as exc:  # noqa: BLE001
            status = getattr(getattr(exc, "response", None), "status_code", None)
            reuse_result = {"rejected": True, "handshake_status": status, "error": type(exc).__name__}

        self.scenarios.append(
            {
                "scenario": "WebSocket 断线重连：新票据 + after_sequence 补发断线期间事件，旧票据一次性拒绝",
                "started_at": started,
                "session_id": self.session_id,
                "published_sequences": [e1["sequence"], e2["sequence"], e3["sequence"]],
                "ticket1_status": ticket1["status"],
                "first_connection_events": [
                    {"sequence": item["sequence"], "type": item["type"], "current_step": item.get("current_step")}
                    for item in first_events
                ],
                "resumed_events": [
                    {"sequence": item["sequence"], "type": item["type"], "current_step": item.get("current_step")}
                    for item in resumed_events
                ],
                "ticket_reuse_attempt": reuse_result,
            }
        )

    async def run(self) -> None:
        EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
        print(f"[{now_iso()}] 清理旧隔离环境并启动 postgres/redis ...", flush=True)
        compose("down", "-v", "--remove-orphans", check=False)
        compose("up", "-d", "--wait", "postgres", "redis")
        print(f"[{now_iso()}] 执行 Alembic 迁移 ...", flush=True)
        migrate = compose("run", "--rm", "--no-deps", "backend", "alembic", "upgrade", "head", timeout=180)
        (EVIDENCE_DIR / "logs").mkdir(parents=True, exist_ok=True)
        (EVIDENCE_DIR / "logs" / "alembic_migrate.log").write_text(migrate.stdout + migrate.stderr, encoding="utf-8")
        print(f"[{now_iso()}] 启动 backend/worker 容器 ...", flush=True)
        compose("up", "-d", "backend", "worker")
        await wait_until(
            lambda: self._ready_after_boot(), timeout=60, label="backend ready after boot"
        )
        await self.seed()
        print(f"[{now_iso()}] 种子完成 user_id={self.user_id} session_id={self.session_id}", flush=True)

        steps = [
            ("fi01_worker_kill", self.scenario_fi01_worker_kill),
            ("fi03_duplicate_delivery", self.scenario_fi03_duplicate_delivery),
            ("fi04_retry_dead_letter", self.scenario_fi04_retry_and_dead_letter),
            ("fi02_redis_faults", self.scenario_fi02_redis_write_stop_and_outage),
            ("fi09_database_outage", self.scenario_fi09_database_outage),
            ("ws_reconnect", self.scenario_ws_reconnect),
        ]
        for name, func in steps:
            print(f"[{now_iso()}] 执行场景 {name} ...", flush=True)
            t0 = time.monotonic()
            await func()
            self.scenarios[-1]["executed_seconds"] = round(time.monotonic() - t0, 2)
            self.save_logs(f"after_{name}")
            print(f"[{now_iso()}] 场景 {name} 完成，用时 {time.monotonic() - t0:.1f}s", flush=True)

        tasks = await self.query(
            "SELECT id, task_type, status, attempt_count, max_attempts, worker_id, error_code, "
            "started_at, finished_at, created_at FROM async_tasks ORDER BY id"
        )
        attempts = await self.query(
            "SELECT task_id, attempt_no, worker_id, status, error_code, error_message, started_at, finished_at "
            "FROM async_task_attempts ORDER BY task_id, attempt_no"
        )
        probe = await self.query("SELECT * FROM fi_probe_log ORDER BY id")
        self.save_logs("final")
        ps = compose("ps", "--format", "json", check=False)
        images = docker(
            "images",
            "--format",
            "{{.Repository}}:{{.Tag}} {{.ID}} {{.Size}}",
            check=False,
        ).stdout.splitlines()
        report = {
            "generated_at": now_iso(),
            "started_at": self.started_at,
            "docker": {
                "command": DOCKER,
                "server_version": docker("version", "--format", "{{.Server.Version}}").stdout.strip(),
                "images": [line for line in images if "heritagelink" in line or "pgvector" in line or "redis" in line],
                "compose_ps": ps.stdout.strip(),
            },
            "seed": {"user_id": self.user_id, "session_id": self.session_id},
            "scenarios": self.scenarios,
            "database_snapshot": {"async_tasks": self.jsonable(tasks), "async_task_attempts": self.jsonable(attempts), "fi_probe_log": self.jsonable(probe)},
        }
        path = EVIDENCE_DIR / "result.json"
        path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"[{now_iso()}] 证据已写入 {path}", flush=True)
        print(
            json.dumps(
                [
                    {
                        "scenario": item["scenario"],
                        "key_result": self.summarize(item),
                    }
                    for item in self.scenarios
                ],
                ensure_ascii=False,
                indent=2,
            ),
            flush=True,
        )
        compose("down", "-v", "--remove-orphans", check=False)
        await self.host_db.dispose()

    def summarize(self, item: dict[str, Any]) -> str:
        if "final_task" in item:
            task = item["final_task"]
            return f"task={task['id']} status={task['status']} attempts={task['attempt_count']} error={task.get('error_code')}"
        if "retry" in item:
            return f"retry={item['retry']['final_task']['status']}/{item['retry']['final_task'].get('error_code')} perm={item['permanent']['final_task']['status']}/{item['permanent']['final_task'].get('error_code')}"
        if "redis_write_stop" in item:
            return (
                f"write_stop_publish_error={bool(item['redis_write_stop']['publish_error'])}; "
                f"outage_task={item['redis_outage']['final_task']['status']}; "
                f"worker_state={item['redis_outage']['worker_container_after']['state']}; "
                f"after_recovery={item['after_redis_recovered']['final_task']['status']}"
            )
        if "health_while_db_down" in item:
            return (
                f"live={item['health_while_db_down']['live_status']} ready={item['health_while_db_down']['ready_status']} "
                f"recovered={item['recovered_task']['final_task']['status']}"
            )
        if "resumed_events" in item:
            return f"first={[e['sequence'] for e in item['first_connection_events']]} resumed={[e['sequence'] for e in item['resumed_events']]} reuse_rejected={item['ticket_reuse_attempt'].get('rejected')}"
        return "ok"

    async def _ready_after_boot(self) -> bool:
        try:
            state = await self.health()
            return state["ready_status"] == 200
        except Exception:  # noqa: BLE001
            return False


if __name__ == "__main__":
    asyncio.run(Runner().run())
