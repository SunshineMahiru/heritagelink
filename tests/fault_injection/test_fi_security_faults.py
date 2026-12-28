"""FI-05 / FI-06：对象级越权访问与 JWT 会话故障注入（P4-16，EV-03 与架构 10.1）。

- FI-05：买家/其他传承人越权访问作品、草稿、匹配与定价，直接篡改路径 ID 无效；
- FI-06：Refresh 并发重放触发家族撤销、登出后 Access 失效、账号禁用后访问被拒。
"""

from __future__ import annotations

from dataclasses import replace

from api_support import ApiEnv, auth_header
from app.core.security import REFRESH_COOKIE_NAME
from tests.auth_support import (
    TEST_ORIGIN,
    AuthEnv,
    clearing_cookies,
    refresh_token_from,
    register_buyer,
)


def _work_payload(**overrides) -> dict:
    payload = {
        "title": "青花缠枝莲纹梅瓶",
        "description": "手工拉坯，青花分水绘制。",
        "craft_type": "ceramic",
        "sub_type": "blue_and_white",
        "style_tags": ["traditional_pattern"],
        "image_ids": [1, 2],
    }
    payload.update(overrides)
    return payload


# ---------------------------------------------------------------------------
# FI-05 对象级权限（越权访问、路径 ID 篡改、模型传参身份字段）
# ---------------------------------------------------------------------------
def test_fi05_buyer_and_other_inheritor_cannot_access_foreign_work() -> None:
    env = ApiEnv()
    try:
        _owner_uid, owner_token = env.register_inheritor(1)
        _, other_token = env.register_inheritor(2)
        _, buyer_token = env.register_buyer(1)

        created = env.client.post(
            "/api/v1/works",
            json=_work_payload(),
            headers={**auth_header(owner_token), "Idempotency-Key": "fi05-work-1"},
        )
        assert created.status_code == 201, created.text
        work_id = created.json()["data"]["id"]

        # 买家不能创建作品、读取草稿详情或调用传承人专属写操作
        assert (
            env.client.post(
                "/api/v1/works",
                json=_work_payload(image_ids=[3]),
                headers={
                    **auth_header(buyer_token),
                    "Idempotency-Key": "fi05-buyer-work",
                },
            ).status_code
            == 403
        )
        buyer_read = env.client.get(
            f"/api/v1/works/{work_id}", headers=auth_header(buyer_token)
        )
        # 非所有者访问他人草稿统一按资源不存在处理（防枚举），不得暴露 403 存在性差异。
        assert buyer_read.status_code == 404 and buyer_read.json()["code"] == 40401

        # 其他传承人直接篡改路径 ID：详情/更新/删除/下架均被拒绝
        other = auth_header(other_token)
        other_get = env.client.get(f"/api/v1/works/{work_id}", headers=other)
        assert other_get.status_code == 404 and other_get.json()["code"] == 40401
        update = env.client.put(
            f"/api/v1/works/{work_id}",
            json={"title": "越权修改", "version": 1},
            headers=other,
        )
        assert update.status_code == 403 and update.json()["code"] == 40303
        delete = env.client.delete(f"/api/v1/works/{work_id}", headers=other)
        assert delete.status_code == 403 and delete.json()["code"] == 40303
        unpublish = env.client.post(
            f"/api/v1/works/{work_id}/unpublish",
            json={"reason": "越权下架", "expected_status": "published"},
            headers=other,
        )
        assert unpublish.status_code == 403 and unpublish.json()["code"] == 40303

        # 不存在的资源 ID 返回 404，防止枚举
        missing = env.client.get(
            "/api/v1/works/99999", headers=auth_header(owner_token)
        )
        assert missing.status_code == 404 and missing.json()["code"] == 40401

        # 公开列表不返回草稿；买家不能访问传承人「我的作品」
        public = env.client.get("/api/v1/works", headers=auth_header(buyer_token))
        assert public.status_code == 200 and all(
            item["id"] != work_id for item in public.json()["data"]["items"]
        )
        mine = env.client.get("/api/v1/works/mine", headers=auth_header(buyer_token))
        assert mine.status_code == 403
    finally:
        env.close()


def test_fi05_market_match_and_pricing_boundaries() -> None:
    env = ApiEnv()
    try:
        _, owner_token = env.register_inheritor(1)
        _, other_token = env.register_inheritor(2)
        _, buyer_token = env.register_buyer(1)

        # 匹配列表仅作品所有者可查
        assert (
            env.client.get(
                "/api/v1/market/matches/1", headers=auth_header(owner_token)
            ).status_code
            == 200
        )
        foreign_match = env.client.get(
            "/api/v1/market/matches/1", headers=auth_header(other_token)
        )
        assert (
            foreign_match.status_code == 403 and foreign_match.json()["code"] == 40303
        )

        # 买家不能请求定价；其他传承人不能为他人作品定价或确认定价
        pricing_body = {"work_id": 1, "material_cost": "100", "hours_spent": "10"}
        buyer_pricing = env.client.post(
            "/api/v1/market/pricing",
            json=pricing_body,
            headers=auth_header(buyer_token),
        )
        assert (
            buyer_pricing.status_code == 403 and buyer_pricing.json()["code"] == 40301
        )

        foreign_pricing = env.client.post(
            "/api/v1/market/pricing",
            json=pricing_body,
            headers=auth_header(other_token),
        )
        assert (
            foreign_pricing.status_code == 403
            and foreign_pricing.json()["code"] == 40303
        )

        created = env.client.post(
            "/api/v1/market/pricing",
            json=pricing_body,
            headers=auth_header(owner_token),
        )
        assert created.status_code == 200, created.text
        pricing_id = created.json()["data"]["pricing_id"]

        confirm_body = {
            "price_min": "380",
            "price_max": "420",
            "expected_work_status": "analyzed",
        }
        foreign_confirm = env.client.post(
            f"/api/v1/market/pricing/{pricing_id}/confirm",
            json=confirm_body,
            headers={
                **auth_header(other_token),
                "Idempotency-Key": "fi05-confirm-foreign",
            },
        )
        assert (
            foreign_confirm.status_code == 403
            and foreign_confirm.json()["code"] == 40303
        )

        # 直接伪造路径/请求体中的身份字段不生效（模型禁止额外字段或忽略客户端传入）
        tampered = env.client.post(
            f"/api/v1/market/pricing/{pricing_id}/confirm",
            json={**confirm_body, "confirmed_by": 2},
            headers={
                **auth_header(owner_token),
                "Idempotency-Key": "fi05-confirm-tamper",
            },
        )
        assert tampered.status_code == 400 and tampered.json()["code"] == 40001
    finally:
        env.close()


def test_fi05_create_work_rejects_foreign_or_bound_images() -> None:
    env = ApiEnv()
    try:
        env.register_inheritor(1)
        _, token = env.register_inheritor(2)
        # 图片 1 归属用户 1，当前用户 2 无法使用；图片 9 已绑定作品 999；图片 10 已过期；空列表不合法。
        # 四类入参均在请求校验阶段返回精确的 40001 参数校验错误，不混入 403/409。
        for index, image_ids in enumerate(([1], [9], [10], []), start=1):
            response = env.client.post(
                "/api/v1/works",
                json=_work_payload(image_ids=image_ids),
                headers={
                    **auth_header(token),
                    "Idempotency-Key": f"fi05-image-{index}",
                },
            )
            assert response.status_code == 400, (image_ids, response.text)
            assert response.json()["code"] == 40001
        # 越权引用他人图片的错误明细必须明确指出图片归属校验失败
        foreign = env.client.post(
            "/api/v1/works",
            json=_work_payload(image_ids=[1]),
            headers={**auth_header(token), "Idempotency-Key": "fi05-image-foreign-check"},
        )
        assert any(
            item["field"] == "body.image_ids[0]" and item["code"] == "image_not_owned"
            for item in foreign.json()["errors"]
        )
    finally:
        env.close()


# ---------------------------------------------------------------------------
# FI-06 JWT 刷新重放、并发、登出与禁用账号
# ---------------------------------------------------------------------------
def _refresh(env: AuthEnv, token: str | None, *, origin: str | None = TEST_ORIGIN):
    client = env.new_client()
    try:
        headers = {"Origin": origin} if origin is not None else {}
        cookies = {REFRESH_COOKIE_NAME: token} if token is not None else {}
        return client.post("/api/v1/auth/refresh", headers=headers, cookies=cookies)
    finally:
        client.close()


def test_fi06_refresh_reuse_revokes_whole_family() -> None:
    env = AuthEnv()
    try:
        registered = register_buyer(env.client)
        assert registered.status_code == 201, registered.text
        token_1 = refresh_token_from(registered)
        assert token_1
        old_access = registered.json()["data"]["access_token"]

        rotated = _refresh(env, token_1)
        assert rotated.status_code == 200, rotated.text
        token_2 = refresh_token_from(rotated)
        new_access = rotated.json()["data"]["access_token"]
        assert token_2 != token_1

        # 并发/重放旧 Refresh Token：第二次失败并判定泄漏，撤销整个家族
        replay = _refresh(env, token_1)
        assert replay.status_code == 401 and replay.json()["code"] == 40102
        assert clearing_cookies(replay)
        sessions = sorted(env.store.sessions.values(), key=lambda item: item.id)
        assert sessions[-1].revoke_reason == "reuse_detected"
        assert sessions[-1].revoked_at is not None

        # 家族撤销后最新 Refresh Token 与 Access Token 均立即失效
        after_family = _refresh(env, token_2)
        assert after_family.status_code == 401 and after_family.json()["code"] == 40102

        # 家族撤销后，已签发 Access Token 与旧 Access Token 均须立即失效（架构 10.1）
        for token in (old_access, new_access):
            me = env.client.get(
                "/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"}
            )
            assert me.status_code == 401 and me.json()["code"] == 40102
    finally:
        env.close()


def test_fi06_logout_and_disabled_account_invalidate_access() -> None:
    env = AuthEnv()
    try:
        first = register_buyer(env.client)
        access = first.json()["data"]["access_token"]
        refresh = refresh_token_from(first)

        logout = env.client.post(
            "/api/v1/auth/logout",
            headers={"Authorization": f"Bearer {access}", "Origin": TEST_ORIGIN},
            cookies={REFRESH_COOKIE_NAME: refresh},
        )
        assert logout.status_code == 204
        me_after = env.client.get(
            "/api/v1/auth/me", headers={"Authorization": f"Bearer {access}"}
        )
        assert me_after.status_code == 401 and me_after.json()["code"] == 40102

        # 新注册账号被管理员禁用后，刷新与访问均返回 40103
        env.client.cookies.clear()
        env.clock.advance(seconds=1)
        second = register_buyer(
            env.client, username="buyer_02", email="buyer02@example.com"
        )
        access_2 = second.json()["data"]["access_token"]
        refresh_2 = refresh_token_from(second)
        user_id = second.json()["data"]["user"]["id"]
        env.store.users[user_id] = replace(env.store.users[user_id], is_active=False)

        disabled_access = env.client.get(
            "/api/v1/auth/me", headers={"Authorization": f"Bearer {access_2}"}
        )
        assert (
            disabled_access.status_code == 401
            and disabled_access.json()["code"] == 40103
        )
        disabled_refresh = _refresh(env, refresh_2)
        assert (
            disabled_refresh.status_code == 401
            and disabled_refresh.json()["code"] == 40103
        )

        # 缺失 Refresh Cookie 的刷新请求按未认证拒绝
        missing_cookie = _refresh(env, None)
        assert (
            missing_cookie.status_code == 401 and missing_cookie.json()["code"] == 40102
        )
    finally:
        env.close()


def test_fi06_expired_access_token_rejected() -> None:
    env = AuthEnv()
    try:
        registered = register_buyer(env.client)
        access = registered.json()["data"]["access_token"]
        # 推进固定时钟超过 Access Token 有效期（15 分钟）
        env.clock.advance(seconds=16 * 60)
        me = env.client.get(
            "/api/v1/auth/me", headers={"Authorization": f"Bearer {access}"}
        )
        assert me.status_code == 401
        assert me.json()["code"] == 40101
    finally:
        env.close()
