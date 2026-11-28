"""Coordinator-only account lifecycle. Callers hold a write transaction for mutations."""

import getpass
import hashlib
import os
from pathlib import Path
import re
import secrets
import sqlite3
import sys
import time

from fastapi import HTTPException

ROLES = ("analyst", "owner_a", "owner_b")


def digest(token):
    if not isinstance(token, str) or len(token) > 256:
        raise HTTPException(422, "凭证格式无效")
    return hashlib.sha256(token.encode()).hexdigest()


def password_hash(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=16384, r=8, p=1)


def password_fields(body):
    pw = body.get("password")
    if not isinstance(pw, str) or not 10 <= len(pw) <= 256 or pw.isspace():
        raise HTTPException(422, "密码须为 10 至 256 个字符")
    if pw != body.get("confirm"):
        raise HTTPException(422, "两次输入的密码不一致")
    salt = secrets.token_bytes(16)
    return salt, password_hash(pw, salt)


def migrate(db):
    db.execute(
        "CREATE TABLE IF NOT EXISTS users(name TEXT PRIMARY KEY,salt BLOB,digest BLOB,role TEXT NOT NULL)"
    )
    if "role" not in {r[1] for r in db.execute("PRAGMA table_info(users)")}:
        db.execute("ALTER TABLE users ADD COLUMN role TEXT")
        db.executemany("UPDATE users SET role=name WHERE name=?", [(r,) for r in ROLES])
    db.execute("""CREATE TABLE IF NOT EXISTS invites(id TEXT PRIMARY KEY, token TEXT UNIQUE NOT NULL,
               role TEXT NOT NULL, expires REAL NOT NULL, revoked INTEGER DEFAULT 0, used_by TEXT)""")
    db.execute(
        "CREATE TABLE IF NOT EXISTS resets(name TEXT PRIMARY KEY,token TEXT NOT NULL,expires REAL NOT NULL)"
    )
    db.execute("""CREATE TABLE IF NOT EXISTS upload_audit(version TEXT PRIMARY KEY,batch TEXT,role TEXT,
               name TEXT,state TEXT,created REAL)""")


def role_of(db, name):
    if not isinstance(name, str):
        return None
    row = db.execute("SELECT role FROM users WHERE name=?", (name,)).fetchone()
    return row[0] if row else None


def create_admin(db, password, confirm):
    migrate(db)
    if role_of(db, "admin"):
        raise HTTPException(409, "管理员已初始化")
    salt, hashed = password_fields(dict(password=password, confirm=confirm))
    db.execute(
        "INSERT INTO users(name,role,salt,digest) VALUES('admin','admin',?,?)",
        (salt, hashed),
    )


def invite(db, role):
    if role not in ROLES:
        raise HTTPException(422, "请选择有效业务角色")
    code = secrets.token_urlsafe(24)
    ident = secrets.token_hex(8)
    expires = time.time() + 7 * 86400
    db.execute(
        "INSERT INTO invites(id,token,role,expires) VALUES(?,?,?,?)",
        (ident, digest(code), role, expires),
    )
    return dict(id=ident, code=code, expires=expires)


def valid_invite(db, code):
    row = db.execute(
        "SELECT id,role FROM invites WHERE token=? AND revoked=0 AND used_by IS NULL AND expires>?",
        (digest(code), time.time()),
    ).fetchone()
    if row is None:
        raise HTTPException(422, "邀请码无效、已使用或已过期")
    return row


def register(db, body):
    inv = valid_invite(db, body.get("code"))
    name = body.get("username")
    if (
        not isinstance(name, str)
        or not re.fullmatch(r"[\w-]{2,40}", name)
        or name.casefold() in ("admin", *ROLES)
    ):
        raise HTTPException(
            422, "用户名须为 2 至 40 位文字、数字、下划线或短横线，且不能是系统账号名"
        )
    if role_of(db, name):
        raise HTTPException(409, "该用户名已被使用")
    salt, hashed = password_fields(body)
    db.execute(
        "INSERT INTO users(name,role,salt,digest) VALUES(?,?,?,?)",
        (name, inv["role"], salt, hashed),
    )
    db.execute("UPDATE invites SET used_by=? WHERE id=?", (name, inv["id"]))
    return {"username": name, "role": inv["role"]}


def issue_reset(db, name):
    if role_of(db, name) not in ROLES:
        raise HTTPException(422, "请选择已有业务账号")
    code = secrets.token_urlsafe(24)
    expires = time.time() + 900
    db.execute(
        "INSERT OR REPLACE INTO resets VALUES(?,?,?)", (name, digest(code), expires)
    )
    return dict(code=code, expires=expires)


def reset(db, body):
    name = body.get("username")
    if (
        not isinstance(name, str)
        or db.execute(
            "DELETE FROM resets WHERE name=? AND token=? AND expires>?",
            (name, digest(body.get("code")), time.time()),
        ).rowcount
        != 1
    ):
        raise HTTPException(422, "用户名或重置码无效，或重置码已过期")
    salt, hashed = password_fields(body)
    db.execute("UPDATE users SET salt=?,digest=? WHERE name=?", (salt, hashed, name))
    db.execute("DELETE FROM sessions WHERE name=?", (name,))
    db.execute("DELETE FROM tickets WHERE name=?", (name,))


def main():
    if not sys.stdin.isatty():
        raise SystemExit("请在主机 C 的交互终端运行此命令，以便隐藏输入的密码。")
    state = Path(
        os.environ.get("CONSOLE_STATE", Path.home() / ".local/state/secrecy-console")
    )
    os.umask(0o077)
    state.mkdir(parents=True, exist_ok=True)
    password = getpass.getpass("设置 admin 密码：")
    confirm = getpass.getpass("再次输入密码：")
    try:
        with sqlite3.connect(state / "console.sqlite") as db:
            db.execute("BEGIN IMMEDIATE")
            create_admin(db, password, confirm)
    except HTTPException as exc:
        raise SystemExit(exc.detail)
    print("管理员 admin 已初始化。")


if __name__ == "__main__":
    main()
