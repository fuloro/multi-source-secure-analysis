"""Coordinator catalog and institution-local CSV ingestion."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import sqlite3
import csv
import time
import uuid

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware
from urllib.parse import urlsplit
from . import accounts, cluster, compute, rules, templates
from .accounts import ROLES, password_hash

ROOT = Path(__file__).resolve().parents[2]
UI = ROOT / "frontend/console"
executor = ThreadPoolExecutor(1)


@contextmanager
def database(write=False):
    db = sqlite3.connect(os.environ["CONSOLE_DB"], timeout=10)
    db.row_factory = sqlite3.Row
    try:
        if write:
            db.execute("BEGIN IMMEDIATE")
        yield db
        db.commit()
    finally:
        db.close()


def initialize():
    with database(True) as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS users(name TEXT PRIMARY KEY, salt BLOB, digest BLOB);
        CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY, name TEXT, expires REAL);
        CREATE TABLE IF NOT EXISTS batches(id TEXT PRIMARY KEY, scenario TEXT, analyst TEXT, a TEXT, b TEXT);
        CREATE TABLE IF NOT EXISTS inputs(batch TEXT,role TEXT,version TEXT,receipts INTEGER,state TEXT,PRIMARY KEY(batch,role));
        CREATE TABLE IF NOT EXISTS templates(digest TEXT PRIMARY KEY,key TEXT,version INTEGER,content TEXT, UNIQUE(key,version));
        CREATE TABLE IF NOT EXISTS tickets(token TEXT PRIMARY KEY, batch TEXT, role TEXT, expires REAL);
        CREATE TABLE IF NOT EXISTS checks(id TEXT PRIMARY KEY, analyst TEXT, rule TEXT, a TEXT, b TEXT);
        CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,batch TEXT,status TEXT,result TEXT,error TEXT);
        """)
        db.execute("BEGIN IMMEDIATE")
        accounts.migrate(db)
        if "name" not in {r[1] for r in db.execute("PRAGMA table_info(tickets)")}:
            db.execute("ALTER TABLE tickets ADD COLUMN name TEXT")
        for item in templates.builtins():
            db.execute(
                "INSERT OR IGNORE INTO templates VALUES(?,?,?,?)",
                (item["digest"], item["key"], 1, json.dumps(item)),
            )
        db.execute("DELETE FROM tickets")
        db.execute("DELETE FROM inputs")  # Nodes hold only in-memory shares.
        db.execute(
            "UPDATE jobs SET status='FAILED',error='服务已重启，请重新提交' WHERE status IN ('QUEUED','RUNNING')"
        )
        for name in ROLES:
            if db.execute("SELECT 1 FROM users WHERE name=?", (name,)).fetchone():
                continue
            password = os.environ.get(
                "PASSWORD_" + name.upper()
            ) or secrets.token_urlsafe(12)
            salt = secrets.token_bytes(16)
            db.execute(
                "INSERT INTO users(name,salt,digest,role) VALUES(?,?,?,?)",
                (name, salt, password_hash(password, salt), name),
            )
            print(f"首次登录 {name}  密码 {password}", flush=True)


def ident(request):
    token = request.cookies.get("session", "")
    with database() as db:
        row = db.execute(
            "SELECT name FROM sessions WHERE token=? AND expires>?",
            (hashlib.sha256(token.encode()).hexdigest(), time.time()),
        ).fetchone()
    if not row:
        raise HTTPException(401, "请先登录")
    return row[0]


def batch_for(db, bid, user):
    row = db.execute(
        "SELECT * FROM batches WHERE id=? AND ? IN (analyst,a,b)", (bid, user)
    ).fetchone()
    if not row:
        raise HTTPException(404, "找不到这个批次")
    return row


def get_template(db, ref):
    if not isinstance(ref, str):
        raise HTTPException(422, "模板标识格式错误")
    row = db.execute(
        "SELECT content FROM templates WHERE digest=? OR (key=? AND version=1)",
        (ref, ref),
    ).fetchone()
    if not row:
        raise HTTPException(422, "任务模板不存在")
    return json.loads(row[0])


def required_role(user, role):
    with database() as db:
        actual = accounts.role_of(db, user)
    if actual != role:
        raise HTTPException(403, "当前账号无权执行此操作")


def check_idle(db, bid):
    if db.execute(
        "SELECT 1 FROM jobs WHERE batch=? AND status IN ('QUEUED','RUNNING')", (bid,)
    ).fetchone():
        raise HTTPException(409, "本批次正在计算，请等待任务完成")


def run_job(jid, a, b, scenario, rule):
    with database(True) as db:
        db.execute("UPDATE jobs SET status='RUNNING' WHERE id=?", (jid,))
    try:
        result = compute.execute(jid, a, b, scenario, rule)
        state, error = "SUCCEEDED", None
    except Exception:
        import traceback

        traceback.print_exc()
        state, error, result = (
            "FAILED",
            "检验未完成，请确认节点在线并重新提交两方文件后重试",
            None,
        )
    with database(True) as db:
        db.execute(
            "UPDATE jobs SET status=?,result=?,error=? WHERE id=?",
            (state, json.dumps(result), error, jid),
        )


def base_app():
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=[urlsplit(url).hostname for url in cluster.config()["origins"]],
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[cluster.origin(2)],
        allow_credentials=True,
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type", "Authorization"],
    )

    @app.get("/ready")
    def ready():
        return {"rank": cluster.config()["rank"]}

    @app.middleware("http")
    async def origin_guard(request, call_next):
        if request.method == "POST" and request.headers.get("origin") not in (
            None,
            cluster.origin(2),
        ):
            return Response(status_code=403)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        return response

    return app


def update_upload(rank, action, body):
    role = ("owner_a", "owner_b")[rank]
    bid = body["batch"]
    with database(True) as db:
        if action == "claim":
            hashed = hashlib.sha256(body["ticket"].encode()).hexdigest()
            ticket = db.execute(
                "DELETE FROM tickets WHERE token=? AND batch=? AND role=? AND expires>? RETURNING name",
                (hashed, bid, role, time.time()),
            ).fetchone()
            if not ticket:
                raise ValueError("凭证无效")
            user = ticket["name"]
            batch = batch_for(db, bid, user)
            if batch["a" if rank == 0 else "b"] != user:
                raise ValueError("分配不匹配")
            check_idle(db, bid)
            previous = db.execute(
                "SELECT version FROM inputs WHERE batch=? AND role=?", (bid, role)
            ).fetchone()
            version = uuid.uuid4().hex
            db.execute(
                "INSERT OR REPLACE INTO inputs VALUES(?,?,?,0,'SENDING')",
                (bid, role, version),
            )
            db.execute(
                "INSERT INTO upload_audit VALUES(?,?,?,?,?,?)",
                (version, bid, role, user, "SENDING", time.time()),
            )
            return dict(
                template=get_template(db, batch["scenario"]),
                version=version,
                previous=previous[0] if previous else None,
            )
        n, status = body["receipts"], body["state"]
        if (
            type(n) is not int
            or not 0 <= n <= 3
            or status not in ("SENDING", "FAILED", "READY")
            or (status == "READY" and n != 3)
        ):
            raise ValueError("回执格式错误")
        update = db.execute(
            "UPDATE inputs SET receipts=?,state=? WHERE batch=? AND role=? AND version=? AND state='SENDING'",
            (n, status, bid, role, body["version"]),
        )
        if update.rowcount != 1:
            raise ValueError("上传版本已替换")
        db.execute(
            "UPDATE upload_audit SET state=? WHERE version=?", (status, body["version"])
        )
        return True


def input_app(role):
    app = base_app()

    @app.post("/upload/{bid}")
    async def upload(bid: str, request: Request):
        auth = request.headers.get("Authorization", "")
        if not auth.startswith("Bearer "):
            raise HTTPException(403, "需要本机构的上传凭证")
        try:
            claim = cluster.rpc(2, "claim", dict(batch=bid, ticket=auth[7:]))
        except ValueError as exc:
            raise HTTPException(403, "上传凭证已失效，请重试") from exc
        except OSError as exc:
            raise HTTPException(503, "批次服务离线") from exc
        version = claim["version"]
        receipts = 0

        def report(status):
            cluster.rpc(
                2,
                "receipt",
                dict(batch=bid, version=version, receipts=receipts, state=status),
            )

        try:
            data = bytearray()
            async for chunk in request.stream():
                if len(data) + len(chunk) > 65536:
                    raise HTTPException(413, "文件超过 64 KiB")
                data.extend(chunk)
            template = templates.check(claim["template"])
            if request.headers.get("content-type", "").startswith("application/json"):
                package = json.loads(data)
                if (
                    not isinstance(package, dict)
                    or package.get("digest") != template["digest"]
                ):
                    raise ValueError("上传模板版本已变更")
                raw, mapping = package.get("csv"), package.get("mapping")
                if not isinstance(raw, str) or not isinstance(mapping, dict):
                    raise ValueError("缺少映射或 CSV")
            else:
                if "legacy" not in template:
                    raise ValueError("请先映射本机构的 CSV 列")
                raw, mapping = data.decode("utf-8-sig"), None
            left = role == "owner_a"
            rows = templates.parse_input(raw, template, left, mapping)
            shares = compute.split_columns(
                rows, "subject", "group" if left else "value", template["capacity"]
            )
            for rank in range(3):
                cluster.rpc(
                    rank,
                    "put",
                    dict(
                        version=version,
                        digest=template["digest"],
                        batch=bid,
                        shares=shares[rank],
                    ),
                )
                receipts += 1
                report("READY" if receipts == 3 else "SENDING")
        except Exception as exc:
            try:
                report("FAILED")
            except (OSError, ValueError):
                pass
            if isinstance(exc, (ValueError, csv.Error)):
                raise HTTPException(422, str(exc)) from exc
            if isinstance(exc, HTTPException):
                raise
            raise HTTPException(503, "检验未完成：节点未全部确认，请重新上传") from exc
        finally:
            if claim["previous"]:
                for rank in range(3):
                    try:
                        cluster.rpc(
                            rank, "drop", {"version": claim["previous"]}, timeout=2
                        )
                    except (OSError, ValueError):
                        pass
        return {"state": "READY"}

    return app


def web_app():
    app = base_app()

    @app.get("/")
    def page():
        return FileResponse(UI / "index.html")

    @app.get("/app.js")
    def script():
        return FileResponse(UI / "dist/app.js", media_type="text/javascript")

    @app.get("/console.css")
    def css():
        return FileResponse(UI / "console.css", media_type="text/css")

    @app.post("/api/invitations/preview")
    def preview(body: dict):
        with database() as db:
            return {"role": accounts.valid_invite(db, body.get("code"))["role"]}

    @app.post("/api/register")
    def register(body: dict):
        with database(True) as db:
            return accounts.register(db, body)

    @app.post("/api/reset-password")
    def reset_password(body: dict):
        with database(True) as db:
            accounts.reset(db, body)
        return {"ok": True}

    @app.get("/api/admin/accounts")
    def directory(request: Request):
        required_role(ident(request), "admin")
        with database() as db:
            users = [
                dict(r) for r in db.execute("SELECT name,role FROM users ORDER BY name")
            ]
            invites = [
                dict(r)
                for r in db.execute(
                    """SELECT id,role,expires,used_by,CASE WHEN used_by IS NOT NULL THEN 'used'
                    WHEN revoked THEN 'revoked' WHEN expires<=? THEN 'expired' ELSE 'active' END AS status
                    FROM invites ORDER BY rowid DESC""",
                    (time.time(),),
                )
            ]
        return dict(users=users, invites=invites)

    @app.post("/api/admin/invitations")
    def invite(body: dict, request: Request):
        required_role(ident(request), "admin")
        with database(True) as db:
            return accounts.invite(db, body.get("role"))

    @app.post("/api/admin/invitations/{invite_id}/revoke")
    def revoke(invite_id: str, request: Request):
        required_role(ident(request), "admin")
        with database(True) as db:
            if (
                db.execute(
                    "UPDATE invites SET revoked=1 WHERE id=? AND used_by IS NULL AND revoked=0 AND expires>?",
                    (invite_id, time.time()),
                ).rowcount
                != 1
            ):
                raise HTTPException(409, "邀请码已失效")
        return {"ok": True}

    @app.post("/api/admin/reset-codes")
    def reset_code(body: dict, request: Request):
        required_role(ident(request), "admin")
        with database(True) as db:
            return accounts.issue_reset(db, body.get("username"))

    @app.post("/api/login")
    def login(body: dict, response: Response):
        name, password = body.get("username"), body.get("password")
        if (
            not isinstance(name, str)
            or len(name) > 40
            or not isinstance(password, str)
            or len(password) > 256
        ):
            raise HTTPException(401, "账号或密码错误")
        with database(True) as db:
            u = db.execute("SELECT * FROM users WHERE name=?", (name,)).fetchone()
            hashed = password_hash(password, u["salt"] if u else bytes(16))
            if not u or not hmac.compare_digest(u["digest"], hashed):
                raise HTTPException(401, "账号或密码错误")
            token = secrets.token_urlsafe(32)
            db.execute(
                "INSERT INTO sessions VALUES(?,?,?)",
                (hashlib.sha256(token.encode()).hexdigest(), name, time.time() + 28800),
            )
        response.set_cookie(
            "session",
            token,
            httponly=True,
            secure=cluster.origin(2).startswith("https://"),
            samesite="strict",
            max_age=28800,
        )
        return {"user": name, "role": u["role"]}

    @app.post("/api/logout")
    def logout(request: Request, response: Response):
        with database(True) as db:
            db.execute(
                "DELETE FROM sessions WHERE token=?",
                (
                    hashlib.sha256(
                        request.cookies.get("session", "").encode()
                    ).hexdigest(),
                ),
            )
        response.delete_cookie("session")
        return {"ok": True}

    @app.get("/api/state")
    def state(request: Request):
        user = ident(request)
        with database() as db:
            role = accounts.role_of(db, user)
            if role == "admin":
                return dict(
                    user=user,
                    role=role,
                    batches=[],
                    templates=[],
                    nodes=[],
                    capacities=[],
                )
            batches = []
            for row in db.execute(
                "SELECT * FROM batches WHERE ? IN (analyst,a,b) ORDER BY rowid DESC",
                (user,),
            ):
                bid = row["id"]
                inputs = {
                    r["role"]: {"receipts": r["receipts"], "state": r["state"]}
                    for r in db.execute("SELECT * FROM inputs WHERE batch=?", (bid,))
                }
                job = db.execute(
                    """SELECT jobs.id,status,error,result,rule FROM jobs
                       JOIN checks ON jobs.id=checks.id WHERE batch=?
                       AND EXISTS (SELECT 1 FROM inputs WHERE inputs.batch=jobs.batch AND role='owner_a' AND version=checks.a)
                       AND EXISTS (SELECT 1 FROM inputs WHERE inputs.batch=jobs.batch AND role='owner_b' AND version=checks.b)
                       ORDER BY jobs.rowid DESC LIMIT 1""",
                    (bid,),
                ).fetchone()
                batches.append(
                    dict(
                        id=bid,
                        scenario=get_template(db, row["scenario"])["digest"],
                        members=dict(
                            analyst=row["analyst"], owner_a=row["a"], owner_b=row["b"]
                        ),
                        inputs=inputs,
                        job=dict(
                            id=job["id"],
                            status=job["status"],
                            error=job["error"],
                            rule=json.loads(job["rule"]),
                            verdict=json.loads(job["result"])
                            if job["status"] == "SUCCEEDED"
                            else None,
                        )
                        if job and user == row["analyst"]
                        else None,
                    )
                )
            catalog = [
                json.loads(r[0])
                for r in db.execute("SELECT content FROM templates ORDER BY rowid")
            ]
        return dict(
            user=user,
            role=role,
            batches=batches,
            nodes=cluster.node_status(),
            templates=catalog,
            capacities=templates.CAPACITIES,
        )

    @app.get("/api/templates")
    def catalog(request: Request):
        user = ident(request)
        with database() as db:
            if accounts.role_of(db, user) == "admin":
                raise HTTPException(403, "管理员仅管理账号")
            return [
                json.loads(r[0])
                for r in db.execute("SELECT content FROM templates ORDER BY rowid")
            ]

    @app.post("/api/templates")
    def publish(body: dict, request: Request):
        required_role(ident(request), "analyst")
        try:
            spec = templates.definition(body.get("definition"))
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        with database(True) as db:
            base = body.get("base")
            if base is None:
                key, version = uuid.uuid4().hex, 1
            else:
                old = get_template(db, base)
                if "legacy" in old:
                    raise HTTPException(422, "预置模板可复制后另存")
                key, version = old["key"], old["version"] + 1
                if (
                    db.execute(
                        "SELECT MAX(version) FROM templates WHERE key=?", (key,)
                    ).fetchone()[0]
                    != old["version"]
                ):
                    raise HTTPException(409, "已有更新版本，请重新选择")
            item = templates.seal(key, version, spec)
            db.execute(
                "INSERT INTO templates VALUES(?,?,?,?)",
                (item["digest"], key, version, json.dumps(item)),
            )
        return item

    @app.post("/api/batches")
    def create(body: dict, request: Request):
        user = ident(request)
        required_role(user, "analyst")
        scenario = body.get("scenario")
        if not isinstance(scenario, str):
            raise HTTPException(422, "场景无效")
        bid = uuid.uuid4().hex
        with database(True) as db:
            a, b = body.get("owner_a"), body.get("owner_b")
            if (
                accounts.role_of(db, a) != "owner_a"
                or accounts.role_of(db, b) != "owner_b"
            ):
                raise HTTPException(422, "请分别填写已注册的机构 A、B 用户名")
            scenario = get_template(db, scenario)["digest"]
            db.execute(
                "INSERT INTO batches VALUES(?,?,?,?,?)",
                (bid, scenario, user, a, b),
            )
        return {"id": bid}

    @app.post("/api/batches/{bid}/upload-ticket")
    def ticket(bid: str, request: Request):
        user = ident(request)
        token = secrets.token_urlsafe(32)
        with database(True) as db:
            role = accounts.role_of(db, user)
            if role not in ("owner_a", "owner_b"):
                raise HTTPException(403, "请使用机构账号")
            batch = batch_for(db, bid, user)
            template = get_template(db, batch["scenario"])
            check_idle(db, bid)
            db.execute(
                "DELETE FROM tickets WHERE expires<=? OR (batch=? AND role=?)",
                (time.time(), bid, role),
            )
            db.execute(
                "INSERT INTO tickets(token,batch,role,expires,name) VALUES(?,?,?,?,?)",
                (
                    hashlib.sha256(token.encode()).hexdigest(),
                    bid,
                    role,
                    time.time() + 120,
                    user,
                ),
            )
        return dict(
            url=cluster.origin(0 if role == "owner_a" else 1) + "/upload/" + bid,
            token=token,
            digest=template["digest"],
        )

    @app.post("/api/batches/{bid}/checks")
    def submit(bid: str, body: dict, request: Request):
        user = ident(request)
        required_role(user, "analyst")
        with database(True) as db:
            batch = batch_for(db, bid, user)
            scenario = get_template(db, batch["scenario"])
            try:
                rules.validate(body, scenario)
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
            check_idle(db, bid)
            versions = dict(
                db.execute(
                    "SELECT role,version FROM inputs WHERE batch=? AND state='READY'",
                    (bid,),
                )
            )
            if len(versions) != 2:
                raise HTTPException(409, "等待两方输入就绪")
            if not all(cluster.node_status()):
                raise HTTPException(503, "检验未完成，有节点离线")
            jid = uuid.uuid4().hex
            db.execute("INSERT INTO jobs VALUES(?,?,'QUEUED',NULL,NULL)", (jid, bid))
            db.execute(
                "INSERT INTO checks VALUES(?,?,?,?,?)",
                (jid, user, json.dumps(body), versions["owner_a"], versions["owner_b"]),
            )
        executor.submit(
            run_job, jid, versions["owner_a"], versions["owner_b"], scenario, body
        )
        return {"id": jid}

    return app
