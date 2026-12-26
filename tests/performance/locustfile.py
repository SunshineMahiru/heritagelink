"""P4-05 性能测试 Locust 脚本（测试计划 4.7 / 需求 2.4、6.3）。

口径：
- QPS 场景（``--tags qps``）：50 在线用户，核心接口 QPS >= 20，错误率 < 1%；仅统计
  /health/live、/works、/works/mine、/market/trends、/knowledge/search 等常规接口，
  长任务接口（上传、分析受理、轮询）不进入 QPS。
- 长任务场景（``--tags long``）：单独用少量用户执行，记录上传 ≤3s、分析受理 ≤2s、
  首段/首个进度 ≤10s（REST 轮询近似，WS 精确口径待 P3-11 后补充）与完整报告 ≤120s。
- 模型调用打桩：后端 ``LLM_BASE_URL`` 指向 ``mock_llm_server.py``，推理服务打桩待 P2-22 /
  P3-26 契约就绪后在同一场景中替换；报告必须注明 mock 范围。

环境变量：
- ``PERF_BASE_URL``（默认 http://127.0.0.1:8000）
- ``PERF_USERNAME`` / ``PERF_PASSWORD``：已存在的测试账号（勿写入仓库）
- ``PERF_ACCESS_TOKEN``：可选；压测前单次登录取得的访问令牌（登录接口 IP 限流 10 次/分钟，50 并发只读 QPS 场景复用同一令牌，避免每个虚拟用户登录触发 429）
- ``PERF_UPLOAD_IMAGE``：长任务使用的 ≤1MB 压缩测试图片路径（可由 tests/fixtures 生成）
- ``PERF_WORK_ID``：不提供上传图片时，复用已有作品 ID 重新发起分析（作品须属于测试账号）
- ``PERF_LONG_TASK_ENABLED=1``：开启长任务请求（否则 long 任务不发送请求）
"""

from __future__ import annotations

import os
import time
import uuid

from locust import HttpUser, between, tag, task


def _env_flag(name: str) -> bool:
    return os.getenv(name, "").strip().lower() in ("1", "true", "yes", "on")


class HeritagePerfUser(HttpUser):
    """单虚拟用户：登录一次后执行常规接口与可选长任务。"""

    host = os.getenv("PERF_BASE_URL", "http://127.0.0.1:8000")
    wait_time = between(1, 2)

    username = os.getenv("PERF_USERNAME", "")
    password = os.getenv("PERF_PASSWORD", "")
    # 可选：调用方在压测前单次登录取得的访问令牌。登录接口有 IP 限流（10 次/分钟），
    # 50 个虚拟用户同时触发 on_start 登录会大量返回 429；QPS 场景为只读接口，可复用同一令牌。
    preissued_token = os.getenv("PERF_ACCESS_TOKEN", "")
    upload_image = os.getenv("PERF_UPLOAD_IMAGE", "")
    seed_work_id = os.getenv("PERF_WORK_ID", "")
    long_task_enabled = _env_flag("PERF_LONG_TASK_ENABLED")

    def on_start(self) -> None:
        self.access_token: str | None = self.preissued_token or None
        self._warned_long_task = False
        if self.access_token:
            return
        if not (self.username and self.password):
            return
        with self.client.post(
            "/api/v1/auth/login",
            json={"identifier": self.username, "password": self.password},
            name="AUTH login",
            catch_response=True,
        ) as response:
            if response.status_code == 200:
                payload = response.json().get("data", {})
                self.access_token = payload.get("access_token")
            else:
                response.failure(f"login failed: HTTP {response.status_code}")

    def _headers(self, idempotency_key: str | None = None) -> dict[str, str]:
        headers: dict[str, str] = {"X-Request-ID": str(uuid.uuid4())}
        if self.access_token:
            headers["Authorization"] = f"Bearer {self.access_token}"
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        return headers

    @tag("qps")
    @task(1)
    def health_live(self) -> None:
        # 存活探针挂在应用根路径 /health/live（不在 /api/v1 下），与 backend/app/api/health.py 一致
        self.client.get("/health/live", name="QPS GET /health/live")

    @tag("qps")
    @task(3)
    def list_public_works(self) -> None:
        self.client.get(
            "/api/v1/works",
            params={"page": 1, "page_size": 12, "sort": "created_at_desc"},
            headers=self._headers(),
            name="QPS GET /works",
        )

    @tag("qps")
    @task(2)
    def list_my_works(self) -> None:
        if not self.access_token:
            return
        self.client.get(
            "/api/v1/works/mine",
            params={"page": 1, "page_size": 10},
            headers=self._headers(),
            name="QPS GET /works/mine",
        )

    @tag("qps")
    @task(2)
    def market_trends(self) -> None:
        if not self.access_token:
            return
        self.client.get(
            "/api/v1/market/trends",
            params={"craft_type": "ceramic", "sub_type": "blue_and_white", "time_range": "6m"},
            headers=self._headers(),
            name="QPS GET /market/trends",
        )

    @tag("qps")
    @task(2)
    def knowledge_search(self) -> None:
        if not self.access_token:
            return
        self.client.get(
            "/api/v1/knowledge/search",
            params={"query": "青花瓷 分水技法", "craft_type": "ceramic", "top_k": 5},
            headers=self._headers(),
            name="QPS GET /knowledge/search",
        )

    def _warn_long_task_once(self, message: str) -> None:
        if not self._warned_long_task:
            self._warned_long_task = True
            print(f"[P4-05 long task skipped] {message}")

    @tag("long")
    @task(1)
    def analysis_long_task(self) -> None:
        if not self.long_task_enabled:
            return
        if not self.access_token:
            self._warn_long_task_once("missing PERF_USERNAME/PERF_PASSWORD or login failed")
            return

        work_id: int | None = None
        if self.upload_image:
            with open(self.upload_image, "rb") as image_file:
                with self.client.post(
                    "/api/v1/works/upload-image",
                    files={"file": (os.path.basename(self.upload_image), image_file, "image/jpeg")},
                    data={"purpose": "work"},
                    headers=self._headers(),
                    name="LONG upload image (<=3s)",
                    catch_response=True,
                ) as response:
                    if response.status_code != 201:
                        response.failure(f"upload failed: HTTP {response.status_code}")
                        return
                    image_id = response.json().get("data", {}).get("image_id")
        elif self.seed_work_id:
            work_id = int(self.seed_work_id)
            image_id = None
        else:
            self._warn_long_task_once("set PERF_UPLOAD_IMAGE or PERF_WORK_ID")
            return

        if work_id is None:
            create_payload = {
                "title": f"性能测试作品-{uuid.uuid4().hex[:8]}",
                "description": None,
                "craft_type": "ceramic",
                "sub_type": "blue_and_white",
                "style_tags": [],
                "image_ids": [image_id],
            }
            with self.client.post(
                "/api/v1/works",
                json=create_payload,
                headers=self._headers(f"perf-work-{uuid.uuid4()}"),
                name="LONG create work",
                catch_response=True,
            ) as response:
                if response.status_code != 201:
                    response.failure(f"create work failed: HTTP {response.status_code}")
                    return
                work_id = response.json().get("data", {}).get("id")
        if not work_id:
            self._warn_long_task_once("no work_id returned")
            return

        started = time.perf_counter()
        with self.client.post(
            f"/api/v1/works/{work_id}/analysis",
            json={"expected_status": "analyzed" if self.seed_work_id else "draft"},
            headers=self._headers(f"perf-analysis-{uuid.uuid4()}"),
            name="LONG analysis accepted (<=2s)",
            catch_response=True,
        ) as response:
            if response.status_code != 202:
                response.failure(f"analysis accepted failed: HTTP {response.status_code}")
                return
            task_id = response.json().get("data", {}).get("task_id")
        accepted_at = time.perf_counter()
        if not task_id:
            self._warn_long_task_once("no task_id returned")
            return

        first_progress_seen = False
        first_progress_at: float | None = None
        deadline = time.perf_counter() + 130
        while time.perf_counter() < deadline:
            time.sleep(0.5)
            with self.client.get(
                f"/api/v1/analysis-tasks/{task_id}",
                headers=self._headers(),
                name="LONG analysis poll",
                catch_response=True,
            ) as response:
                if response.status_code != 200:
                    response.failure(f"poll failed: HTTP {response.status_code}")
                    break
                data = response.json().get("data", {})
            if not first_progress_seen and (data.get("current_step") or data.get("progress", 0) > 0):
                first_progress_seen = True
                first_progress_at = time.perf_counter()
                first_delay = first_progress_at - started
                print(f"[P4-05] first progress after {first_delay:.2f}s (accepted in {accepted_at - started:.2f}s)")
            if data.get("status") in ("succeeded", "failed"):
                elapsed = time.perf_counter() - started
                print(
                    f"[P4-05] analysis {data.get('status')} in {elapsed:.2f}s "
                    f"(first_progress={'yes' if first_progress_seen else 'no'})"
                )
                break
        else:
            print("[P4-05] analysis exceeded 120s wait window (likely failed SLA)")
