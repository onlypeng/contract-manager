"""Standalone CRUD for contract groups (project / business line / customer cluster).

Contracts still store a ``group_name`` text value, which keeps all historical
queries and exports working. This module owns the master list of valid names.
"""
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from .db import get_db
from .permissions import (
    current_user, login_required, role_required, visible_contract_where,
)
from .utils import log_action, now_str

groups_bp = Blueprint("groups", __name__)
MANAGERS = ("admin", "legal")


def group_choices(db, current=None, include_inactive=True):
    """Return dict rows for group select boxes.

    A historical free-text value that no longer exists in the master table is
    prepended so old contracts can still be edited without losing their group.
    """
    sql = "SELECT id, name, description, is_active FROM contract_group"
    if not include_inactive:
        sql += " WHERE is_active = 1"
    sql += " ORDER BY sort_order, name"
    rows = [dict(row) for row in db.execute(sql).fetchall()]
    if current and current != "__none__" and all(
        row["name"] != current for row in rows
    ):
        rows.insert(0, {
            "id": None,
            "name": current,
            "description": "历史分组（未在分组管理中定义）",
            "is_active": 0,
        })
    return rows


def active_group_names(db):
    """Names that may be selected when creating a contract."""
    return {
        row["name"]
        for row in db.execute(
            "SELECT name FROM contract_group WHERE is_active = 1"
        ).fetchall()
    }


@groups_bp.route("/groups")
@login_required
def list_groups():
    db = get_db()
    user = current_user()
    scope_sql, scope_params = visible_contract_where(user)
    rows = db.execute(
        f"""SELECT g.*, COUNT(c.id) AS contract_count,
                   SUM(CASE WHEN c.status NOT IN ('archived', 'terminated')
                            THEN 1 ELSE 0 END) AS active_count,
                   SUM(CASE WHEN c.source = 'external' THEN 1 ELSE 0 END) AS external_count,
                   SUM(COALESCE(c.amount, 0)) AS amount_sum
              FROM contract_group g
              LEFT JOIN contract c ON c.group_name = g.name AND ({scope_sql})
             GROUP BY g.id
             ORDER BY g.is_active DESC, g.sort_order, g.name""",
        scope_params,
    ).fetchall()
    unassigned = db.execute(
        f"""SELECT COUNT(*) AS total, SUM(COALESCE(amount, 0)) AS amount_sum
              FROM contract c
             WHERE ({scope_sql}) AND (c.group_name IS NULL OR c.group_name = '')""",
        scope_params,
    ).fetchone()
    all_groups = db.execute(
        "SELECT id, name FROM contract_group ORDER BY sort_order, name"
    ).fetchall()
    return render_template(
        "groups/list.html",
        groups=rows,
        unassigned=unassigned,
        all_groups=all_groups,
        # Plain list for the delete dialog's migrate-target picker.
        group_options=[{"id": row["id"], "name": row["name"]} for row in all_groups],
        can_manage=user["role"] in MANAGERS,
    )


@groups_bp.route("/groups/new", methods=["GET", "POST"])
@role_required(*MANAGERS)
def new_group():
    db = get_db()
    if request.method == "POST":
        form = request.form
        name = form.get("name", "").strip()
        errors = []
        if not name:
            errors.append("分组名称不能为空。")
        elif len(name) > 50:
            errors.append("分组名称不能超过 50 个字符。")
        elif name == "未分组":
            errors.append("“未分组”是系统保留名称，不能用作分组名。")
        if name and db.execute(
            "SELECT 1 FROM contract_group WHERE name = ?", (name,)
        ).fetchone():
            errors.append("分组名称已存在，请换一个名称。")
        if errors:
            for error in errors:
                flash(error, "danger")
            return render_template("groups/form.html", group=None, form=form)

        now = now_str()
        cursor = db.execute(
            """INSERT INTO contract_group
                 (name, description, is_active, sort_order, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (
                name,
                form.get("description", "").strip() or None,
                1 if form.get("is_active") else 0,
                form.get("sort_order", type=int) or 0,
                now, now,
            ),
        )
        db.commit()
        log_action("group", "create", object_id=cursor.lastrowid,
                   detail=f"新建分组 {name}")
        flash(f"分组「{name}」已创建。", "success")
        return redirect(url_for("groups.list_groups"))

    return render_template("groups/form.html", group=None, form={"is_active": 1})


@groups_bp.route("/groups/<int:group_id>/edit", methods=["GET", "POST"])
@role_required(*MANAGERS)
def edit_group(group_id):
    db = get_db()
    group = db.execute(
        "SELECT * FROM contract_group WHERE id = ?", (group_id,)
    ).fetchone()
    if group is None:
        abort(404)

    linked = db.execute(
        "SELECT COUNT(*) AS c FROM contract WHERE group_name = ?",
        (group["name"],),
    ).fetchone()["c"]

    if request.method == "POST":
        form = request.form
        name = form.get("name", "").strip()
        errors = []
        if not name:
            errors.append("分组名称不能为空。")
        elif len(name) > 50:
            errors.append("分组名称不能超过 50 个字符。")
        elif name == "未分组":
            errors.append("“未分组”是系统保留名称，不能用作分组名。")
        if name and db.execute(
            "SELECT 1 FROM contract_group WHERE name = ? AND id != ?",
            (name, group_id),
        ).fetchone():
            errors.append("分组名称已存在，请换一个名称。")
        if errors:
            for error in errors:
                flash(error, "danger")
            return render_template(
                "groups/form.html", group=group, form=form, linked=linked
            )

        renamed = name != group["name"]
        synced = 0
        # Renaming must not silently orphan contracts; sync is opt-out.
        if renamed and linked and form.get("sync_contracts"):
            synced = linked
            db.execute(
                "UPDATE contract SET group_name = ?, updated_at = ? "
                "WHERE group_name = ?",
                (name, now_str(), group["name"]),
            )

        db.execute(
            """UPDATE contract_group SET
                 name = ?, description = ?, is_active = ?, sort_order = ?, updated_at = ?
               WHERE id = ?""",
            (
                name,
                form.get("description", "").strip() or None,
                1 if form.get("is_active") else 0,
                form.get("sort_order", type=int) or 0,
                now_str(), group_id,
            ),
        )
        db.commit()
        detail = f"编辑分组 {group['name']} → {name}"
        if synced:
            detail += f"，同步 {synced} 个合同"
        log_action("group", "update", object_id=group_id, detail=detail)
        flash(f"分组已更新" + (f"，并同步了 {synced} 个合同。" if synced else "。"), "success")
        return redirect(url_for("groups.list_groups"))

    return render_template(
        "groups/form.html",
        group=group,
        form={
            "name": group["name"],
            "description": group["description"] or "",
            "is_active": group["is_active"],
            "sort_order": group["sort_order"],
        },
        linked=linked,
    )


@groups_bp.route("/groups/<int:group_id>/toggle", methods=["POST"])
@role_required(*MANAGERS)
def toggle_group(group_id):
    db = get_db()
    group = db.execute(
        "SELECT id, name, is_active FROM contract_group WHERE id = ?",
        (group_id,),
    ).fetchone()
    if group is None:
        abort(404)
    new_value = 0 if group["is_active"] else 1
    db.execute(
        "UPDATE contract_group SET is_active = ?, updated_at = ? WHERE id = ?",
        (new_value, now_str(), group_id),
    )
    db.commit()
    log_action("group", "toggle", object_id=group_id,
               detail=f"分组 {group['name']} 设为{'启用' if new_value else '停用'}")
    flash(f"分组「{group['name']}」已{'启用' if new_value else '停用'}。", "success")
    return redirect(url_for("groups.list_groups"))


@groups_bp.route("/groups/<int:group_id>/delete", methods=["POST"])
@role_required(*MANAGERS)
def delete_group(group_id):
    db = get_db()
    group = db.execute(
        "SELECT id, name FROM contract_group WHERE id = ?", (group_id,)
    ).fetchone()
    if group is None:
        abort(404)

    linked = db.execute(
        "SELECT COUNT(*) AS c FROM contract WHERE group_name = ?",
        (group["name"],),
    ).fetchone()["c"]
    target_name = None
    if linked:
        migrate_to = request.form.get("migrate_to", "").strip()
        if not migrate_to:
            flash(
                f"分组「{group['name']}」下还有 {linked} 个合同，"
                "请先选择迁移目标（可迁到“未分组”）再删除。",
                "danger",
            )
            return redirect(url_for("groups.list_groups"))
        if migrate_to != "__none__":
            try:
                target_id = int(migrate_to)
            except ValueError:
                abort(400)
            target = db.execute(
                "SELECT name FROM contract_group WHERE id = ? AND id != ?",
                (target_id, group_id),
            ).fetchone()
            if target is None:
                abort(400)
            target_name = target["name"]

    if linked:
        db.execute(
            "UPDATE contract SET group_name = ?, updated_at = ? WHERE group_name = ?",
            (target_name, now_str(), group["name"]),
        )
    db.execute("DELETE FROM contract_group WHERE id = ?", (group_id,))
    db.commit()
    log_action(
        "group", "delete", object_id=group_id,
        detail=(f"删除分组 {group['name']}，迁移 {linked} 个合同至 "
                f"{target_name or '未分组'}"),
    )
    flash(
        f"分组「{group['name']}」已删除"
        + (f"，{linked} 个合同已迁至「{target_name or '未分组'}」。" if linked else "。"),
        "success",
    )
    return redirect(url_for("groups.list_groups"))
