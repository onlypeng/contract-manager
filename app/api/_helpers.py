"""Shared helpers for the JSON API: responses, JWT and auth decorators.

The API is stateless: every request carries ``Authorization: Bearer <token>``.
File downloads additionally accept ``?token=`` because the browser cannot set
headers on a plain link.
"""
import base64
import hashlib
import hmac
import json
import time
from functools import wraps

from flask import Blueprint, current_app, g, jsonify, request

from ..db import get_db

# The blueprint lives here so every route module can import it from one place
# without creating an import cycle through ``app.api``.
api_bp = Blueprint("api", __name__, url_prefix="/api")

TOKEN_TTL_SECONDS = 12 * 3600


# ---------------------------------------------------------------------------
# Responses
# ---------------------------------------------------------------------------
def ok(data=None, **extra):
    payload = {"data": data}
    payload.update(extra)
    # Endpoints that only return a message should surface it at the top level
    # so clients can always read ``response.message``.
    if isinstance(data, dict) and set(data) == {"message"} and "message" not in payload:
        payload["message"] = data["message"]
    return jsonify(payload)


def fail(message, status=400, errors=None):
    payload = {"error": message}
    if errors:
        payload["errors"] = errors
    return jsonify(payload), status


def body():
    """JSON body as a dict; falls back to form data for multipart requests."""
    payload = request.get_json(silent=True)
    if isinstance(payload, dict):
        return payload
    return request.form.to_dict()


def arg(name, default=""):
    value = request.args.get(name)
    return (value or default).strip() if isinstance(value, str) else default


def arg_int(name, default=None):
    try:
        return int(request.args.get(name))
    except (TypeError, ValueError):
        return default


def as_dict(row):
    return dict(row) if row is not None else None


def as_list(rows):
    return [dict(row) for row in rows]


# ---------------------------------------------------------------------------
# JWT (HS256, no external dependency)
# ---------------------------------------------------------------------------
def _b64encode(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64decode(text):
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


def _secret():
    return current_app.config["SECRET_KEY"].encode("utf-8")


def create_token(user_id, ttl=TOKEN_TTL_SECONDS):
    now = int(time.time())
    header = {"alg": "HS256", "typ": "JWT"}
    payload = {"sub": int(user_id), "iat": now, "exp": now + ttl}
    segments = ".".join(
        _b64encode(json.dumps(part, separators=(",", ":")).encode("utf-8"))
        for part in (header, payload)
    )
    signature = hmac.new(_secret(), segments.encode("ascii"), hashlib.sha256).digest()
    return segments + "." + _b64encode(signature)


def decode_token(token):
    """Return the payload dict for a valid token, else ``None``."""
    if not token or token.count(".") != 2:
        return None
    segments, signature = token.rsplit(".", 1)
    expected = hmac.new(_secret(), segments.encode("ascii"), hashlib.sha256).digest()
    try:
        provided = _b64decode(signature)
    except (ValueError, TypeError):
        return None
    if not hmac.compare_digest(expected, provided):
        return None
    try:
        payload = json.loads(_b64decode(segments.split(".")[1]))
    except (ValueError, TypeError):
        return None
    if not isinstance(payload, dict) or payload.get("exp", 0) < time.time():
        return None
    return payload


def _request_token():
    header = request.headers.get("Authorization", "")
    if header.lower().startswith("bearer "):
        return header[7:].strip()
    return arg("token") or None


def resolve_user():
    """Load the caller from the bearer token; cached on ``g`` per request."""
    if hasattr(g, "_api_user"):
        return g._api_user
    user = None
    payload = decode_token(_request_token())
    if payload and payload.get("sub"):
        user = get_db().execute(
            "SELECT * FROM user WHERE id = ? AND is_active = 1", (payload["sub"],)
        ).fetchone()
    g._api_user = user
    if user is not None:
        g._api_user_id = user["id"]
    return user


def api_login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if resolve_user() is None:
            return fail("登录状态已失效，请重新登录。", 401)
        return view(*args, **kwargs)

    return wrapped


def api_role_required(*roles):
    def decorator(view):
        @wraps(view)
        @api_login_required
        def wrapped(*args, **kwargs):
            user = resolve_user()
            if user["role"] != "admin" and user["role"] not in roles:
                return fail("你没有权限执行该操作。", 403)
            return view(*args, **kwargs)

        return wrapped

    return decorator


def load_contract(contract_id, action="view"):
    """Fetch a contract and enforce the same scope rules as the Jinja app."""
    from ..permissions import can_edit_contract, can_view_contract

    user = resolve_user()
    contract = get_db().execute(
        "SELECT * FROM contract WHERE id = ?", (contract_id,)
    ).fetchone()
    if contract is None:
        return None, fail("合同不存在。", 404)
    allowed = (can_view_contract(user, contract) if action == "view"
               else can_edit_contract(user, contract))
    if not allowed:
        return None, fail("你没有权限访问这份合同。", 403)
    return contract, None
