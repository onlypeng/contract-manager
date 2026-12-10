"""Initialize the database and seed demo users.

Usage:
    python seed.py                 # create missing users
    SEED_RESET=1 python seed.py    # also reset seeded users to default passwords

Default accounts (change them in production):
    admin / Admin@123      (admin)
    legal / Legal@123      (legal)
    zhangsan / Biz@123     (business, 销售部)
    finance / Fin@123      (approver, 财务部)
    viewer / View@123      (viewer, 销售部)
"""
import os

from app import create_app
from app.db import get_db
from app.utils import hash_password, now_str

SEED_USERS = [
    ("admin", "Admin@123", "系统管理员", "admin", "管理层"),
    ("legal", "Legal@123", "李法务", "legal", "法务部"),
    ("zhangsan", "Biz@123", "张三", "business", "销售部"),
    ("finance", "Fin@123", "王财务", "approver", "财务部"),
    ("viewer", "View@123", "观察员", "viewer", "销售部"),
]

app = create_app()
reset = os.environ.get("SEED_RESET", "0") == "1"

with app.app_context():
    db = get_db()
    for username, password, display_name, role, department in SEED_USERS:
        existing = db.execute(
            "SELECT id FROM user WHERE username = ?", (username,)
        ).fetchone()
        if existing and not reset:
            print(f"skip   {username} (already exists)")
            continue
        password_hash = hash_password(password)
        if existing:
            db.execute(
                """UPDATE user SET password_hash = ?, display_name = ?,
                        role = ?, department = ?, is_active = 1 WHERE id = ?""",
                (password_hash, display_name, role, department, existing["id"]),
            )
            print(f"reset  {username}")
        else:
            db.execute(
                """INSERT INTO user
                     (username, password_hash, display_name, role, department, is_active, created_at)
                   VALUES (?, ?, ?, ?, ?, 1, ?)""",
                (username, password_hash, display_name, role, department, now_str()),
            )
            print(f"create {username}")
    db.commit()

print("Seed complete.")
