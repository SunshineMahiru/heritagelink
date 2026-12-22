"""对象级权限与角色校验（P3-12，接口规范 1.7 节）。

服务端只依据认证上下文与数据库记录判断归属，不接受客户端传入的 owner_id /
inheritor_id / buyer_id / confirmed_by 作为授权依据。
"""

from __future__ import annotations

from app.core.errors import ApiError
from app.services.auth import Principal


def require_role(principal: Principal, *roles: str) -> None:
    """角色必须命中允许集合，否则 40301。"""

    if principal.user.role not in roles:
        raise ApiError(403, 40301, "当前角色无权执行该操作")


def require_admin(principal: Principal) -> None:
    require_role(principal, "admin")


def require_inheritor(principal: Principal, *, certified: bool | None = None) -> None:
    """传承人角色及认证状态校验：P0 注册即认证，未认证返回 40302。"""

    require_role(principal, "inheritor")
    if certified is False:
        raise ApiError(403, 40302, "传承人认证状态不满足要求")


def require_buyer(principal: Principal) -> None:
    require_role(principal, "buyer")


def require_owner(principal: Principal, owner_user_id: int, *, hidden: bool = False) -> None:
    """所有者或管理员校验；hidden=True 时对越权读取返回 404 防止枚举。"""

    if principal.user.role == "admin" or principal.user.id == owner_user_id:
        return
    if hidden:
        raise ApiError(404, 40401, "资源不存在")
    raise ApiError(403, 40303, "不是资源所有者或参与者")


def is_public_work(status: str, review_status: str) -> bool:
    """公开可见性：published 且审核通过（P0 免审 not_required 视为通过）。"""

    return status == "published" and review_status in {"not_required", "approved"}
