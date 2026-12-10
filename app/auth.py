"""Login, logout and password change."""
import time

from flask import Blueprint, flash, redirect, render_template, request, session, url_for

from .db import get_db
from .permissions import current_user, login_required
from .utils import hash_password, log_action, now_str, verify_password

auth_bp = Blueprint("auth", __name__)

MAX_LOGIN_FAILURES = 5
LOGIN_LOCK_SECONDS = 15 * 60


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user() is not None:
        return redirect(url_for("contracts.dashboard"))

    if request.method == "POST":
        now_ts = time.time()
        state = session.get("login_fail", {"count": 0, "locked_until": 0})
        if now_ts < state.get("locked_until", 0):
            remain = int(state["locked_until"] - now_ts) + 1
            flash(f"登录失败次数过多，请在 {remain} 秒后重试。", "warning")
            return render_template("login.html")

        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        user = get_db().execute(
            "SELECT * FROM user WHERE username = ?", (username,)
        ).fetchone()

        if user and user["is_active"] and verify_password(password, user["password_hash"]):
            session.clear()
            session["user_id"] = user["id"]
            log_action("user", "login", object_id=user["id"],
                       detail=f"用户 {username} 登录")
            flash(f"欢迎回来，{user['display_name']}。", "success")
            next_url = request.args.get("next") or url_for("contracts.dashboard")
            if not next_url.startswith("/") or next_url.startswith("//"):
                next_url = url_for("contracts.dashboard")
            return redirect(next_url)

        count = state.get("count", 0) + 1
        locked_until = (
            now_ts + LOGIN_LOCK_SECONDS if count >= MAX_LOGIN_FAILURES else 0
        )
        session["login_fail"] = {"count": count, "locked_until": locked_until}
        if locked_until:
            flash("连续登录失败 5 次，已临时锁定 15 分钟。", "danger")
        else:
            flash(
                f"用户名或密码错误，或账号已停用（还可尝试 "
                f"{MAX_LOGIN_FAILURES - count} 次）。",
                "danger",
            )

    return render_template("login.html")


@auth_bp.route("/logout")
@login_required
def logout():
    user = current_user()
    log_action("user", "logout", object_id=user["id"],
               detail=f"用户 {user['username']} 退出")
    session.clear()
    flash("已退出登录。", "info")
    return redirect(url_for("auth.login"))


@auth_bp.route("/change-password", methods=["GET", "POST"])
@login_required
def change_password():
    if request.method == "POST":
        old = request.form.get("old_password", "")
        new = request.form.get("new_password", "")
        confirm = request.form.get("confirm_password", "")
        user = current_user()

        if not verify_password(old, user["password_hash"]):
            flash("原密码不正确。", "danger")
        elif len(new) < 6:
            flash("新密码至少 6 位。", "danger")
        elif new != confirm:
            flash("两次输入的新密码不一致。", "danger")
        else:
            db = get_db()
            db.execute(
                "UPDATE user SET password_hash = ? WHERE id = ?",
                (hash_password(new), user["id"]),
            )
            db.commit()
            log_action("user", "update", object_id=user["id"], detail="修改密码")
            flash("密码已修改。", "success")
            return redirect(url_for("contracts.dashboard"))

    return render_template("change_password.html")
