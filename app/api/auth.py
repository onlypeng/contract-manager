"""Login, current user and password change."""
import time

from flask import request

from ..db import get_db
from ..roles import roles_for_user
from ..utils import hash_password, log_action, verify_password
from ._helpers import (
    api_bp, api_login_required, body, create_ticket, create_token, fail, ok,
    public, resolve_user, revoke_tokens,
)

MAX_LOGIN_FAILURES = 5
LOCK_SECONDS = 15 * 60
# Process-local throttle keyed by (username, IP) so an attacker who knows a
# username cannot lock that account out for everyone else. The API is
# stateless otherwise; a multi-worker deployment should move this to Redis.
_attempts = {}
# Hard cap on tracked keys to bound memory growth under distributed guessing.
_MAX_TRACKED_KEYS = 5000


def _client_ip():
    """Best-effort client IP; X-Forwarded-For is only trusted from a proxy."""
    forwarded = request.headers.get("X-Forwarded-For", "")
    if forwarded:
        return forwarded.split(",", 1)[0].strip()
    return request.remote_addr or "unknown"


def _user_payload(user):
    return {
        "id": user["id"],
        "username": user["username"],
        "display_name": user["display_name"],
        "role": user["role"],
        "roles": roles_for_user(user),
        "department": user["department"],
        "department_id": user["department_id"],
        "gender": user["gender"],
        "original_location": user["original_location"],
        "is_active": bool(user["is_active"]),
    }


@api_bp.post("/auth/login")
@public
def login():
    payload = body()
    username = (payload.get("username") or "").strip()
    password = payload.get("password") or ""

    key = (username, _client_ip())
    state = _attempts.get(key, {"count": 0, "locked_until": 0})
    now = time.time()
    if now < state["locked_until"]:
        return fail(
            f"登录失败次数过多，请在 {int(state['locked_until'] - now) + 1} 秒后重试。",
            429,
        )

    user = get_db().execute(
        "SELECT * FROM user WHERE username = ?", (username,)
    ).fetchone()
    if not user or not user["is_active"] or not verify_password(password, user["password_hash"]):
        state["count"] += 1
        if state["count"] >= MAX_LOGIN_FAILURES:
            state["locked_until"] = now + LOCK_SECONDS
            state["count"] = 0
        _attempts[key] = state
        # Evict expired entries so guessing many usernames cannot grow the
        # dictionary without bound.
        if len(_attempts) > _MAX_TRACKED_KEYS:
            for stale in [k for k, v in _attempts.items()
                          if v.get("locked_until", 0) <= now]:
                _attempts.pop(stale, None)
        remaining = MAX_LOGIN_FAILURES - state["count"] if state["count"] else 0
        return fail(
            "用户名或密码错误，或账号已停用。" if not remaining
            else f"用户名或密码错误，或账号已停用（还可尝试 {remaining} 次）。",
            401,
        )

    _attempts.pop(key, None)
    log_action("user", "login", object_id=user["id"], detail=f"用户 {username} 登录")
    return ok({
        "token": create_token(user["id"], user["token_version"]),
        "user": _user_payload(user),
    })


@api_bp.get("/auth/me")
@api_login_required
def me():
    return ok(_user_payload(resolve_user()))


@api_bp.post("/auth/change-password")
@api_login_required
def change_password():
    payload = body()
    old = payload.get("old_password") or ""
    new = payload.get("new_password") or ""
    confirm = payload.get("confirm_password") or ""
    user = resolve_user()

    if not verify_password(old, user["password_hash"]):
        return fail("原密码不正确。")
    if len(new) < 6:
        return fail("新密码至少 6 位。")
    if new != confirm:
        return fail("两次输入的新密码不一致。")

    db = get_db()
    db.execute(
        "UPDATE user SET password_hash = ? WHERE id = ?",
        (hash_password(new), user["id"]),
    )
    revoke_tokens(user["id"])
    log_action("user", "update", object_id=user["id"], detail="修改密码")
    return ok({"message": "密码已修改，请使用新密码重新登录。"})


@api_bp.post("/auth/preview-ticket")
@api_login_required
def preview_ticket():
    """Mint a short-lived, resource-bound ticket for inline preview/download.

    The caller must be logged in (header token). The returned ticket is meant
    to be placed in a real http(s) URL (new tab / <img src>) so the browser
    never needs a ``blob:`` URL and the long-lived token never enters a URL.
    ``res`` is validated for shape only; the actual permission check happens
    on the preview route against the user the ticket resolves to.
    """
    import re

    payload = body()
    resource = str((payload or {}).get("res") or "").strip()
    # f:<contract_id>:<file_id> / b:<contract_id>:<file_id> /
    # t:<template_id> / s:seal (company seal image)
    if not re.fullmatch(r"(?:[fbt]:\d+(?::\d+)?|s:seal)", resource):
        return fail("资源标识无效。", 422)
    user = resolve_user()
    ticket = create_ticket(
        user["id"], user["token_version"], "preview", resource=resource
    )
    return ok({"ticket": ticket, "res": resource})


@api_bp.post("/auth/logout")
@api_login_required
def logout():
    """Revoke the caller's tokens so they cannot be replayed."""
    revoke_tokens(resolve_user()["id"])
    return ok({"message": "已退出登录。"})
