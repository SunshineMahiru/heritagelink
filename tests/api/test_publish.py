"""发布管理接口自动化用例（P4-03，接口规范 7.2~7.9）。

覆盖 AC-07：文案生成会话、草稿保存/编辑/拒绝、确认发布（站内与外部手工）与发布记录；
每类均包含正常、参数异常与权限异常场景。
"""

from __future__ import annotations

from api_support import auth_header
from fastapi.testclient import TestClient
from flow_support import DRAFT_PAYLOAD, FlowEnv, draft_request

GENERATE_URL = "/api/v1/publish/generate-copy"
DRAFTS_URL = "/api/v1/publish/drafts"
CONFIRM_URL = "/api/v1/publish/confirm"
RECORDS_URL = "/api/v1/publish/records"


def _create_draft(env: FlowEnv, *, key: str = "draft-create-1", **overrides) -> dict:
    response = env.client.post(
        DRAFTS_URL,
        json=draft_request(**overrides),
        headers=env.headers(env.inheritor_token, key=key),
    )
    assert response.status_code == 201, response.text
    return response.json()["data"]


# ---------------------------------------------------------------------------
# 权限与认证异常
# ---------------------------------------------------------------------------
def test_publish_routes_require_authentication() -> None:
    env = FlowEnv()
    try:
        for method, url, body in (
            ("POST", GENERATE_URL, {"work_id": 101}),
            ("GET", DRAFTS_URL, None),
            ("POST", DRAFTS_URL, draft_request()),
            (
                "POST",
                CONFIRM_URL,
                {"work_id": 101, "draft_id": 1, "expected_draft_version": 1},
            ),
            ("GET", RECORDS_URL, None),
        ):
            response = env.client.request(method, url, json=body)
            assert response.status_code == 401, response.text
            assert response.json()["code"] == 40101
    finally:
        env.close()


def test_buyer_cannot_use_inheritor_publish_routes() -> None:
    env = FlowEnv()
    try:
        headers = env.headers(env.buyer_token, key="buyer-publish-1")
        generated = env.client.post(
            GENERATE_URL, json={"work_id": 101}, headers=headers
        )
        assert generated.status_code == 403 and generated.json()["code"] == 40301

        created = env.client.post(DRAFTS_URL, json=draft_request(), headers=headers)
        assert created.status_code == 403 and created.json()["code"] == 40301

        listed = env.client.get(DRAFTS_URL, headers=env.headers(env.buyer_token))
        assert listed.status_code == 403 and listed.json()["code"] == 40301

        records = env.client.get(RECORDS_URL, headers=env.headers(env.buyer_token))
        assert records.status_code == 403 and records.json()["code"] == 40301
    finally:
        env.close()


def test_other_inheritor_cannot_access_foreign_drafts() -> None:
    env = FlowEnv()
    try:
        draft = _create_draft(env)
        other = env.headers(env.other_inheritor_token)

        detail = env.client.get(f"{DRAFTS_URL}/{draft['draft_id']}", headers=other)
        assert detail.status_code == 403 and detail.json()["code"] == 40303

        updated = env.client.put(
            f"{DRAFTS_URL}/{draft['draft_id']}",
            json={"title": "越权修改", "version": draft["version"]},
            headers=other,
        )
        assert updated.status_code == 403 and updated.json()["code"] == 40303

        rejected = env.client.post(
            f"{DRAFTS_URL}/{draft['draft_id']}/reject",
            json={"expected_status": "draft", "reason": "越权拒绝"},
            headers=other,
        )
        assert rejected.status_code == 403 and rejected.json()["code"] == 40303

        foreign_work = env.client.get(
            DRAFTS_URL,
            params={"work_id": 103},
            headers=env.headers(env.inheritor_token),
        )
        assert foreign_work.status_code == 403 and foreign_work.json()["code"] == 40303

        foreign_records = env.client.get(
            RECORDS_URL,
            params={"work_id": 103},
            headers=env.headers(env.inheritor_token),
        )
        assert (
            foreign_records.status_code == 403
            and foreign_records.json()["code"] == 40303
        )

        foreign_generate = env.client.post(
            GENERATE_URL,
            json={"work_id": 103},
            headers=env.headers(env.inheritor_token, key="foreign-generate-1"),
        )
        assert (
            foreign_generate.status_code == 403
            and foreign_generate.json()["code"] == 40303
        )
    finally:
        env.close()


# ---------------------------------------------------------------------------
# 文案生成
# ---------------------------------------------------------------------------
def test_generate_copy_starts_session_and_replays() -> None:
    env = FlowEnv()
    try:
        headers = env.headers(env.inheritor_token, key="generate-copy-1")
        response = env.client.post(GENERATE_URL, json={"work_id": 101}, headers=headers)
        assert response.status_code == 202, response.text
        data = response.json()["data"]
        assert data == {
            "session_id": 88,
            "work_id": 101,
            "status": "active",
            "phase": "copywriting",
            "requested_versions": ["ecommerce", "social", "exhibition"],
        }
        assert env.publish_starter.calls == [
            (env.inheritor_uid, 101, ["ecommerce", "social", "exhibition"], None)
        ]

        replay = env.client.post(GENERATE_URL, json={"work_id": 101}, headers=headers)
        assert replay.status_code == 202 and replay.json()["data"]["session_id"] == 88
        assert len(env.publish_starter.calls) == 1

        conflict = env.client.post(
            GENERATE_URL,
            json={"work_id": 101, "instructions": "语气更活泼"},
            headers=headers,
        )
        assert conflict.status_code == 409 and conflict.json()["code"] == 40901
    finally:
        env.close()


def test_generate_copy_validation_errors() -> None:
    env = FlowEnv()
    try:
        missing_key = env.client.post(
            GENERATE_URL,
            json={"work_id": 101},
            headers=auth_header(env.inheritor_token),
        )
        assert missing_key.status_code == 400 and missing_key.json()["code"] == 40001

        cases = [
            {},
            {"work_id": 0},
            {"work_id": 101, "versions": ["social"]},
            {"work_id": 101, "versions": ["social", "social"]},
            {"work_id": 101, "versions": ["social", "invalid"]},
            {"work_id": 101, "instructions": "   "},
            {"work_id": 101, "unknown": True},
        ]
        for index, payload in enumerate(cases, start=1):
            response = env.client.post(
                GENERATE_URL,
                json=payload,
                headers=env.headers(
                    env.inheritor_token, key=f"generate-invalid-{index}"
                ),
            )
            assert response.status_code == 400, payload
            assert response.json()["code"] == 40001
    finally:
        env.close()


def test_generate_copy_rejects_non_matched_work_and_unknown_work() -> None:
    env = FlowEnv()
    try:
        analyzed = env.client.post(
            GENERATE_URL,
            json={"work_id": 102},
            headers=env.headers(env.inheritor_token, key="generate-analyzed-1"),
        )
        assert analyzed.status_code == 409 and analyzed.json()["code"] == 40903

        missing = env.client.post(
            GENERATE_URL,
            json={"work_id": 9999},
            headers=env.headers(env.inheritor_token, key="generate-missing-1"),
        )
        assert missing.status_code == 404 and missing.json()["code"] == 40401
    finally:
        env.close()


def test_generate_copy_custom_versions_and_instructions() -> None:
    env = FlowEnv()
    try:
        response = env.client.post(
            GENERATE_URL,
            json={
                "work_id": 101,
                "versions": ["ecommerce", "social"],
                "instructions": "突出手工绘制",
            },
            headers=env.headers(env.inheritor_token, key="generate-custom-1"),
        )
        assert response.status_code == 202, response.text
        assert response.json()["data"]["requested_versions"] == ["ecommerce", "social"]
        assert env.publish_starter.calls[-1] == (
            env.inheritor_uid,
            101,
            ["ecommerce", "social"],
            "突出手工绘制",
        )
    finally:
        env.close()


# ---------------------------------------------------------------------------
# 草稿生命周期
# ---------------------------------------------------------------------------
def test_create_draft_returns_manual_draft_and_replays() -> None:
    env = FlowEnv()
    try:
        headers = env.headers(env.inheritor_token, key="draft-replay-1")
        created = env.client.post(DRAFTS_URL, json=DRAFT_PAYLOAD, headers=headers)
        assert created.status_code == 201, created.text
        draft = created.json()["data"]
        assert draft["work_id"] == 101
        assert draft["status"] == "draft" and draft["review_status"] == "not_required"
        assert draft["source"] == "manual" and draft["version"] == 1
        assert draft["word_count"] == len(DRAFT_PAYLOAD["content"])
        assert draft["tone"] == "plain"
        assert draft["created_at"] == "2026-12-24T10:00:00Z"

        replay = env.client.post(DRAFTS_URL, json=DRAFT_PAYLOAD, headers=headers)
        assert (
            replay.status_code == 201
            and replay.json()["data"]["draft_id"] == draft["draft_id"]
        )
        assert len(env.publish_store.drafts) == 1

        conflict = env.client.post(
            DRAFTS_URL, json=draft_request(title="另一个标题"), headers=headers
        )
        assert conflict.status_code == 409 and conflict.json()["code"] == 40901
    finally:
        env.close()


def test_create_draft_validation_and_work_state_errors() -> None:
    env = FlowEnv()
    try:
        missing_key = env.client.post(
            DRAFTS_URL, json=DRAFT_PAYLOAD, headers=auth_header(env.inheritor_token)
        )
        assert missing_key.status_code == 400 and missing_key.json()["code"] == 40001

        invalid_payloads = [
            {},
            draft_request(content_type="video"),
            draft_request(title="   "),
            draft_request(content=""),
            draft_request(title="x" * 201),
            draft_request(content="x" * 20001),
            draft_request(tone="x" * 51),
            draft_request(work_id=0),
            {**DRAFT_PAYLOAD, "unexpected": 1},
        ]
        for index, payload in enumerate(invalid_payloads, start=1):
            response = env.client.post(
                DRAFTS_URL,
                json=payload,
                headers=env.headers(env.inheritor_token, key=f"draft-invalid-{index}"),
            )
            assert response.status_code == 400, payload
            assert response.json()["code"] == 40001
            assert response.json()["errors"], payload

        not_ready = env.client.post(
            DRAFTS_URL,
            json=draft_request(work_id=102),
            headers=env.headers(env.inheritor_token, key="draft-analyzed-1"),
        )
        assert not_ready.status_code == 409 and not_ready.json()["code"] == 40903

        missing_work = env.client.post(
            DRAFTS_URL,
            json=draft_request(work_id=9999),
            headers=env.headers(env.inheritor_token, key="draft-missing-work-1"),
        )
        assert missing_work.status_code == 404 and missing_work.json()["code"] == 40401
    finally:
        env.close()


def test_draft_detail_update_and_version_conflict() -> None:
    env = FlowEnv()
    try:
        draft = _create_draft(env)
        headers = env.headers(env.inheritor_token)

        detail = env.client.get(f"{DRAFTS_URL}/{draft['draft_id']}", headers=headers)
        assert (
            detail.status_code == 200
            and detail.json()["data"]["title"] == draft["title"]
        )

        updated = env.client.put(
            f"{DRAFTS_URL}/{draft['draft_id']}",
            json={"title": "最终标题", "content": "修改后的正文内容。", "version": 1},
            headers=headers,
        )
        assert updated.status_code == 200, updated.text
        data = updated.json()["data"]
        assert data["version"] == 2
        assert data["title"] == "最终标题" and data["content"] == "修改后的正文内容。"
        assert data["word_count"] == len("修改后的正文内容。")

        stale = env.client.put(
            f"{DRAFTS_URL}/{draft['draft_id']}",
            json={"content": "并发修改", "version": 1},
            headers=headers,
        )
        assert stale.status_code == 409 and stale.json()["code"] == 40903

        cleared_tone = env.client.put(
            f"{DRAFTS_URL}/{draft['draft_id']}",
            json={"title": "最终标题", "tone": None, "version": 2},
            headers=headers,
        )
        assert (
            cleared_tone.status_code == 200
            and cleared_tone.json()["data"]["tone"] is None
        )
        assert cleared_tone.json()["data"]["version"] == 3
    finally:
        env.close()


def test_update_draft_validation_errors() -> None:
    env = FlowEnv()
    try:
        draft = _create_draft(env)
        headers = env.headers(env.inheritor_token)
        invalid_payloads = [
            {},
            {"version": 1},
            {"title": None, "version": 1},
            {"content": None, "version": 1},
            {"title": "   ", "version": 1},
            {"version": 0},
            {"title": "缺少版本"},
            {"title": "x" * 201, "version": 1},
            {**{"title": "未知字段"}, "version": 1, "extra": 1},
        ]
        for payload in invalid_payloads:
            response = env.client.put(
                f"{DRAFTS_URL}/{draft['draft_id']}", json=payload, headers=headers
            )
            assert response.status_code == 400, payload
            assert response.json()["code"] == 40001

        missing = env.client.put(
            f"{DRAFTS_URL}/9999", json={"title": "x", "version": 1}, headers=headers
        )
        assert missing.status_code == 404 and missing.json()["code"] == 40401
    finally:
        env.close()


def test_reject_draft_and_state_guards() -> None:
    env = FlowEnv()
    try:
        draft = _create_draft(env)
        headers = env.headers(env.inheritor_token)
        url = f"{DRAFTS_URL}/{draft['draft_id']}/reject"

        missing_reason_invalid = env.client.post(
            url, json={"reason": 123, "expected_status": "draft"}, headers=headers
        )
        assert (
            missing_reason_invalid.status_code == 400
            and missing_reason_invalid.json()["code"] == 40001
        )

        rejected = env.client.post(
            url,
            json={"reason": "暂不准备发布", "expected_status": "draft"},
            headers=headers,
        )
        assert rejected.status_code == 200, rejected.text
        data = rejected.json()["data"]
        assert data["draft"]["status"] == "rejected"
        assert (
            env.publish_store.drafts[draft["draft_id"]].reject_reason == "暂不准备发布"
        )
        assert (
            data["work_status"] == "matched" and data["publish_record_created"] is False
        )
        assert env.publish_store.records == {}

        stale_status = env.client.post(
            url, json={"expected_status": "draft"}, headers=headers
        )
        assert stale_status.status_code == 409 and stale_status.json()["code"] == 40903

        missing = env.client.post(
            f"{DRAFTS_URL}/9999/reject",
            json={"expected_status": "draft"},
            headers=headers,
        )
        assert missing.status_code == 404 and missing.json()["code"] == 40401
    finally:
        env.close()


def test_list_drafts_filters_sort_and_validation() -> None:
    env = FlowEnv()
    try:
        first = _create_draft(env, key="list-draft-1", title="第一版")
        env.client.put(
            f"{DRAFTS_URL}/{first['draft_id']}",
            json={"title": "第一版修改", "version": 1},
            headers=env.headers(env.inheritor_token),
        )
        second = _create_draft(
            env, key="list-draft-2", title="第二版", content_type="social", tone=None
        )

        headers = env.headers(env.inheritor_token)
        all_drafts = env.client.get(DRAFTS_URL, headers=headers)
        assert all_drafts.status_code == 200
        payload = all_drafts.json()["data"]
        assert payload["total"] == 2 and [
            item["draft_id"] for item in payload["items"]
        ] == [
            second["draft_id"],
            first["draft_id"],
        ]

        filtered = env.client.get(
            DRAFTS_URL,
            params={"work_id": 101, "content_type": "ecommerce", "status": "draft"},
            headers=headers,
        )
        assert filtered.status_code == 200 and filtered.json()["data"]["total"] == 1

        paginated = env.client.get(
            DRAFTS_URL,
            params={"sort": "created_at_desc", "page": 2, "page_size": 1},
            headers=headers,
        )
        assert paginated.status_code == 200
        assert (
            paginated.json()["data"]["total"] == 2
            and paginated.json()["data"]["total_pages"] == 2
        )
        assert paginated.json()["data"]["items"][0]["draft_id"] == first["draft_id"]

        for params in (
            {"content_type": "video"},
            {"status": "unknown"},
            {"sort": "random"},
            {"page": 0},
            {"page_size": 101},
            {"work_id": 0},
        ):
            bad = env.client.get(DRAFTS_URL, params=params, headers=headers)
            assert bad.status_code == 400, params
            assert bad.json()["code"] == 40001

        missing_work = env.client.get(
            DRAFTS_URL, params={"work_id": 9999}, headers=headers
        )
        assert missing_work.status_code == 404 and missing_work.json()["code"] == 40401
    finally:
        env.close()


# ---------------------------------------------------------------------------
# 确认发布与发布记录
# ---------------------------------------------------------------------------
def test_confirm_heritage_link_publish_and_idempotent_replay() -> None:
    env = FlowEnv()
    try:
        draft = _create_draft(env)
        headers = env.headers(env.inheritor_token, key="confirm-heritage-1")
        payload = env.confirm_payload(
            draft, title="最终标题", content="最终确认的站内发布文案。"
        )

        confirmed = env.client.post(CONFIRM_URL, json=payload, headers=headers)
        assert confirmed.status_code == 201, confirmed.text
        record = confirmed.json()["data"]
        assert record["publish_record_id"] == 1
        assert record["work_id"] == 101 and record["draft_id"] == draft["draft_id"]
        assert record["platform"] == "heritage_link"
        assert (
            record["status"] == "published"
            and record["review_status"] == "not_required"
        )
        assert record["confirmed_by"] == env.inheritor_uid
        assert record["published_url"] == "http://localhost:8000/works/101"
        assert record["copy_text"] is None and record["external_action"] is None
        assert record["published_at"] == "2026-12-24T10:00:00Z"
        assert env.publish_store.works[101].status == "published"

        replay = env.client.post(CONFIRM_URL, json=payload, headers=headers)
        assert replay.status_code == 201
        assert replay.json()["data"]["publish_record_id"] == record["publish_record_id"]
        assert len(env.publish_store.records) == 1

        different_key = env.client.post(
            CONFIRM_URL,
            json=payload,
            headers=env.headers(env.inheritor_token, key="confirm-heritage-2"),
        )
        assert (
            different_key.status_code == 409 and different_key.json()["code"] == 40903
        )

        published_draft = env.client.get(
            f"{DRAFTS_URL}/{draft['draft_id']}",
            headers=env.headers(env.inheritor_token),
        )
        assert published_draft.status_code == 200
        assert published_draft.json()["data"]["status"] == "published"
        assert published_draft.json()["data"]["version"] == draft["version"] + 1
    finally:
        env.close()


def test_confirm_external_manual_publish_keeps_work_status() -> None:
    env = FlowEnv()
    try:
        draft = _create_draft(env)
        payload = env.confirm_payload(draft, platform="external_manual")
        response = env.client.post(
            CONFIRM_URL,
            json=payload,
            headers=env.headers(env.inheritor_token, key="confirm-external-1"),
        )
        assert response.status_code == 201, response.text
        record = response.json()["data"]
        assert record["status"] == "approved"
        assert record["published_url"] is None and record["published_at"] is None
        assert record["external_action"] == "manual_copy"
        assert record["copy_text"] == f"{draft['title']}\n\n{draft['content']}"
        assert env.publish_store.works[101].status == "matched"
    finally:
        env.close()


def test_confirm_publish_validation_and_state_conflicts() -> None:
    env = FlowEnv()
    try:
        draft = _create_draft(env)

        missing_key = env.client.post(
            CONFIRM_URL,
            json=env.confirm_payload(draft),
            headers=auth_header(env.inheritor_token),
        )
        assert missing_key.status_code == 400 and missing_key.json()["code"] == 40001

        bad_payloads = [
            env.confirm_payload(draft, platform="weibo"),
            env.confirm_payload(draft, expected_draft_version=0),
            env.confirm_payload(draft, work_id=0),
            env.confirm_payload(draft, title="   "),
            env.confirm_payload(draft, content=""),
            {**env.confirm_payload(draft), "unknown": 1},
        ]
        for index, payload in enumerate(bad_payloads, start=1):
            response = env.client.post(
                CONFIRM_URL,
                json=payload,
                headers=env.headers(
                    env.inheritor_token, key=f"confirm-invalid-{index}"
                ),
            )
            assert response.status_code == 400, payload
            assert response.json()["code"] == 40001

        stale = env.client.post(
            CONFIRM_URL,
            json=env.confirm_payload(
                draft, expected_draft_version=draft["version"] + 1
            ),
            headers=env.headers(env.inheritor_token, key="confirm-stale-version-1"),
        )
        assert stale.status_code == 409 and stale.json()["code"] == 40903

        wrong_work = env.client.post(
            CONFIRM_URL,
            json=env.confirm_payload(draft, work_id=102),
            headers=env.headers(env.inheritor_token, key="confirm-wrong-work-1"),
        )
        assert wrong_work.status_code == 409 and wrong_work.json()["code"] == 40903

        missing_draft = env.client.post(
            CONFIRM_URL,
            json=env.confirm_payload(draft, draft_id=9999),
            headers=env.headers(env.inheritor_token, key="confirm-missing-draft-1"),
        )
        assert (
            missing_draft.status_code == 404 and missing_draft.json()["code"] == 40401
        )

        # 已下架/已发布作品不允许再次站内发布：先外部发布不改变作品状态，再手工置为 published 后应拒绝
        env.publish_store.works[101] = env.publish_store.works[101].__class__(
            **{**env.publish_store.works[101].__dict__, "status": "published"}
        )
        not_matched = env.client.post(
            CONFIRM_URL,
            json=env.confirm_payload(draft),
            headers=env.headers(env.inheritor_token, key="confirm-not-matched-1"),
        )
        assert not_matched.status_code == 409 and not_matched.json()["code"] == 40903
    finally:
        env.close()


def test_list_publish_records_filters_and_validation() -> None:
    env = FlowEnv()
    try:
        draft = _create_draft(env)
        env.client.post(
            CONFIRM_URL,
            json=env.confirm_payload(draft, platform="external_manual"),
            headers=env.headers(env.inheritor_token, key="records-confirm-1"),
        )
        headers = env.headers(env.inheritor_token)

        listed = env.client.get(RECORDS_URL, headers=headers)
        assert listed.status_code == 200
        data = listed.json()["data"]
        assert data["total"] == 1 and data["page"] == 1 and data["page_size"] == 20
        assert data["items"][0]["platform"] == "external_manual"

        filtered = env.client.get(
            RECORDS_URL,
            params={
                "work_id": 101,
                "platform": "external_manual",
                "status": "approved",
            },
            headers=headers,
        )
        assert filtered.status_code == 200 and filtered.json()["data"]["total"] == 1

        other_owner = env.client.get(
            RECORDS_URL, headers=env.headers(env.other_inheritor_token)
        )
        assert (
            other_owner.status_code == 200 and other_owner.json()["data"]["total"] == 0
        )

        for params in (
            {"platform": "weibo"},
            {"status": "unknown"},
            {"page": 0},
            {"page_size": 101},
            {"work_id": 0},
        ):
            bad = env.client.get(RECORDS_URL, params=params, headers=headers)
            assert bad.status_code == 400, params
            assert bad.json()["code"] == 40001

        missing_work = env.client.get(
            RECORDS_URL, params={"work_id": 9999}, headers=headers
        )
        assert missing_work.status_code == 404 and missing_work.json()["code"] == 40401
    finally:
        env.close()


def test_unconfigured_publish_service_returns_50301() -> None:
    env = FlowEnv()
    try:
        client = TestClient(env.app)
        from app.api.publish import get_publish_service

        original = env.app.dependency_overrides.get(get_publish_service)
        env.app.dependency_overrides.pop(get_publish_service, None)
        try:
            response = client.get(DRAFTS_URL, headers=auth_header(env.inheritor_token))
            assert response.status_code == 503 and response.json()["code"] == 50301
        finally:
            env.app.dependency_overrides[get_publish_service] = original
            client.close()
    finally:
        env.close()
