"""Exercise the same three independent HTTPS host entrypoints used in a LAN."""

import http.cookiejar
import json
import os
from pathlib import Path
import secrets
import signal
import ssl
import sqlite3
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError
from urllib.request import (
    Request,
    build_opener,
    HTTPSHandler,
    HTTPCookieProcessor,
    ProxyHandler,
)
from .cluster import generate
from . import cluster, accounts

ROOT = Path(__file__).resolve().parents[2]


def client(ca):
    return build_opener(
        ProxyHandler({}),
        HTTPSHandler(context=ssl.create_default_context(cafile=str(ca))),
        HTTPCookieProcessor(http.cookiejar.CookieJar()),
    )


def request(browser, url, data=None, status=200, headers=None):
    raw = isinstance(data, bytes)
    payload = data if raw or data is None else json.dumps(data).encode()
    req = Request(
        url,
        data=payload,
        headers={
            "Content-Type": "text/csv" if raw else "application/json",
            **(headers or {}),
        },
    )
    try:
        with browser.open(req, timeout=15) as r:
            code, response = r.status, r.read()
    except HTTPError as exc:
        code, response = exc.code, exc.read()
    assert code == status, (url, code, response[:300])
    return json.loads(response)


def verify_accounts(root, public, users, passwords, processes, restart):
    from concurrent.futures import ThreadPoolExecutor

    admin = users["admin"]
    ca = root / "p2/ca.crt"

    def api(who, path, data=None, status=200):
        return request(who, public + "/api/" + path, data, status)

    def issue(role):
        return api(admin, "admin/invitations", {"role": role})

    def signup(inv, name, pw, status=200, confirm=None):
        return api(
            client(ca),
            "register",
            dict(code=inv["code"], username=name, password=pw, confirm=confirm or pw),
            status,
        )

    def login(name, pw, status=200):
        c = client(ca)
        api(c, "login", dict(username=name, password=pw), status)
        return c

    def expire(table, code):
        assert table in ("invites", "resets")
        with sqlite3.connect(root.parent / "console.sqlite") as db:
            db.execute(
                f"UPDATE {table} SET expires=0 WHERE token=?", (accounts.digest(code),)
            )

    api(users["analyst"], "admin/accounts", status=403)
    inv = issue("owner_a")
    api(admin, "admin/invitations/" + inv["id"] + "/revoke", {})
    api(admin, "invitations/preview", {"code": inv["code"]}, 422)
    inv = issue("owner_b")
    expire("invites", inv["code"])
    api(admin, "invitations/preview", {"code": inv["code"]}, 422)
    api(admin, "admin/invitations", {"role": "admin"}, 422)
    pwd = secrets.token_urlsafe(20)
    roles = {
        "pilot": "analyst",
        "pilot2": "analyst",
        "alice": "owner_a",
        "alice2": "owner_a",
        "bob": "owner_b",
        "bob2": "owner_b",
    }
    for name, role in roles.items():
        inv = issue(role)
        assert api(admin, "invitations/preview", {"code": inv["code"]})["role"] == role
        signup(inv, name, pwd, 422, confirm="mismatch")
        if name == "alice":
            signup(inv, "pilot", pwd, 409)
        signup(inv, name, pwd)
        signup(inv, name + "x", pwd, 422)
        users[name] = login(name, pwd)
    race = issue("analyst")

    def contender(name):
        try:
            signup(race, name, pwd)
            return True
        except AssertionError as exc:
            assert exc.args[0][1] == 422
            return False

    with ThreadPoolExecutor(2) as pool:
        assert sum(pool.map(contender, ["race01", "race02"])) == 1
    spec = dict(scenario="medical_insurance", owner_a="alice", owner_b="bob")
    api(admin, "batches", spec, 403)
    api(users["pilot"], "batches", dict(spec, owner_a="bob"), 422)
    bid = api(users["pilot"], "batches", spec)["id"]
    path = "batches/" + bid
    for outsider in ("pilot2", "alice2", "bob2"):
        assert bid not in {b["id"] for b in api(users[outsider], "state")["batches"]}
    api(users["alice2"], path + "/upload-ticket", {}, 404)
    api(users["bob2"], path + "/upload-ticket", {}, 404)
    api(
        users["pilot2"],
        path + "/checks",
        dict(metric="count", group=1, threshold="2"),
        404,
    )
    folder = ROOT / "backend/groupby/test/medical_insurance/demo"
    for name, role in (("alice", "owner_a"), ("bob", "owner_b")):
        ticket = api(users[name], path + "/upload-ticket", {})
        request(
            users[name],
            ticket["url"],
            next((folder / role).glob("*.csv")).read_bytes(),
            headers={"Authorization": "Bearer " + ticket["token"]},
        )
    api(users["pilot"], path + "/checks", dict(metric="count", group=1, threshold="2"))
    for _ in range(180):
        job = api(users["pilot"], "state")["batches"][0]["job"]
        if job["status"] in ("FAILED", "SUCCEEDED"):
            break
        time.sleep(0.25)
    assert job["verdict"] is True
    with sqlite3.connect(root.parent / "console.sqlite") as db:
        assert set(
            db.execute(
                "SELECT role,name FROM upload_audit WHERE batch=? AND state='READY'",
                (bid,),
            )
        ) == {("owner_a", "alice"), ("owner_b", "bob")}

    def resetcode():
        return api(admin, "admin/reset-codes", {"username": "alice"})["code"]

    newpwd = secrets.token_urlsafe(20)

    def reset(code, status=200):
        api(
            client(ca),
            "reset-password",
            dict(username="alice", code=code, password=newpwd, confirm=newpwd),
            status,
        )

    obsolete = resetcode()
    expire("resets", obsolete)
    reset(obsolete, 422)
    obsolete = resetcode()
    fresh = resetcode()
    reset(obsolete, 422)
    reset(fresh)
    reset(fresh, 422)
    api(users["alice"], "state", status=401)
    login("alice", pwd, 401)
    os.killpg(processes[2].pid, signal.SIGTERM)
    processes[2].wait(timeout=20)
    processes[2] = restart(2)
    for _ in range(150):
        try:
            request(client(ca), public + "/ready")
            break
        except OSError:
            time.sleep(0.2)
    assert bid in {b["id"] for b in api(login("alice", newpwd), "state")["batches"]}
    print(
        "Account migration, invitation races, assigned members, MPC, reset and restart PASS",
        flush=True,
    )


def verify(root, hosts, processes, pw, restart):
    configs = [json.loads((root / f"p{i}/config.json").read_text()) for i in range(3)]
    origins = configs[0]["origins"]
    public = origins[2]
    users = {}
    for name, password in pw.items():
        users[name] = client(root / "p2/ca.crt")
        request(
            users[name], public + "/api/login", dict(username=name, password=password)
        )
    verify_accounts(root, public, users, pw, processes, restart)
    an = users["analyst"]

    def state(bid):
        return next(
            b for b in request(an, public + "/api/state")["batches"] if b["id"] == bid
        )

    def upload(bid, rank, folder, expected=200):
        role = ("owner_a", "owner_b")[rank]
        user = users[role]
        ticket = request(user, public + f"/api/batches/{bid}/upload-ticket", {})
        file = next((folder / role).glob("*.csv")).read_bytes()
        auth = {"Authorization": "Bearer " + ticket["token"]}
        if expected == 200:
            request(user, origins[1 - rank] + "/upload/" + bid, file, 403, auth)
        request(user, ticket["url"], file, expected, auth)
        request(user, ticket["url"], file, 403, auth)

    def wait_job(bid, jid):
        end = time.monotonic() + 100
        while time.monotonic() < end:
            job = state(bid)["job"]
            if job and job["id"] == jid and job["status"] in ("SUCCEEDED", "FAILED"):
                return job
            time.sleep(0.15)
        raise TimeoutError("检验超时")

    def rule(metric, value, group=1):
        return dict(metric=metric, threshold=value, group=group)

    for scenario, cases in [
        (
            "medical_insurance",
            [
                ("count", "2", 1, True),
                ("sum", "20", 1, False),
                ("avg", "10", 1, False),
                ("avg", "0", 3, False),
            ],
        ),
        ("consumer_analysis", [("avg", "1.49", 1, True), ("avg", "1.50", 1, False)]),
    ]:
        bid = request(
            an,
            public + "/api/batches",
            dict(scenario=scenario, owner_a="owner_a", owner_b="owner_b"),
        )["id"]
        check = public + f"/api/batches/{bid}/checks"
        request(an, check, rule("avg", "1"), 409)
        request(users["owner_a"], check, rule("avg", "1"), 403)
        request(an, check, rule("avg", "1.001"), 422)
        request(an, public + f"/api/batches/{bid}/query", {}, 404)
        folder = ROOT / "backend/groupby/test" / scenario / "demo"
        for rank in (0, 1):
            upload(bid, rank, folder)
        for metric, value, group, want in cases:
            body = rule(metric, value, group)
            jid = request(an, check, body)["id"]
            if metric == "count":
                request(an, check, body, 409)
            job = wait_job(bid, jid)
            assert job["status"] == "SUCCEEDED" and job["verdict"] is want, job
            assert set(job) == {"id", "status", "error", "rule", "verdict"}
            request(an, public + f"/api/jobs/{jid}/result?download=true", status=404)
            assert all(
                b["job"] is None
                for b in request(users["owner_b"], public + "/api/state")["batches"]
            )
            print(scenario, group, metric, value, want, "PASS", flush=True)
    definition = dict(
        name="设备维修时长",
        object_label="设备",
        group_label="设备型号",
        groups=["泵型 A", "泵型 B"],
        value_label="维修时长",
        unit="小时",
        precision=2,
        maximum="1000",
        capacity=8,
        metrics=["avg", "count"],
    )
    endpoint = public + "/api/templates"
    request(users["owner_a"], endpoint, {"definition": definition}, 403)
    request(an, endpoint, {"definition": dict(definition, maximum="100000000")}, 422)
    first = request(an, endpoint, {"definition": definition})
    repair = request(
        an,
        public + "/api/batches",
        {"scenario": first["digest"], "owner_a": "owner_a", "owner_b": "owner_b"},
    )["id"]
    second = request(
        an,
        endpoint,
        {
            "base": first["digest"],
            "definition": dict(definition, groups=["泵型 B", "泵型 A"]),
        },
    )
    assert (
        second["version"] == 2
        and second["key"] == first["key"]
        and state(repair)["scenario"] == first["digest"]
    )
    request(an, endpoint, {"base": first["digest"], "definition": definition}, 409)

    def mapped(rank, raw, mapping, expected=200, digest=None):
        owner = users[("owner_a", "owner_b")[rank]]
        grant = request(owner, public + f"/api/batches/{repair}/upload-ticket", {})
        assert grant["digest"] == first["digest"]
        request(
            owner,
            grant["url"],
            dict(csv=raw, mapping=mapping, digest=digest or first["digest"]),
            expected,
            {"Authorization": "Bearer " + grant["token"]},
        )

    left = dict(subject="设备编号", group="机型")
    right = dict(record="工单号", subject="资产编号", value="耗时")
    mapped(0, "设备编号,机型\n1,未知", left, 422)
    mapped(0, "设备编号,机型\n1,泵型 A", left, 422, second["digest"])
    mapped(0, "设备编号,机型\n1,泵型 A\n2,泵型 B", left)
    mapped(1, "工单号,资产编号,耗时\n1,1,0.001", right, 422)
    mapped(1, "工单号,资产编号,耗时\n1,1,1.25\n2,1,1.75", right)
    for val, want in (("1.49", True), ("1.50", False)):
        job = wait_job(
            repair,
            request(an, public + f"/api/batches/{repair}/checks", rule("avg", val))[
                "id"
            ],
        )
        assert job["verdict"] is want, job
    # Use the isolated fixture's coordinator identity to exercise the node-side gate.
    os.environ["CONSOLE_CONFIG"] = str(root / "p2/config.json")
    with sqlite3.connect(root.parent / "console.sqlite") as catalog:
        versions = dict(
            catalog.execute("SELECT role,version FROM inputs WHERE batch=?", (repair,))
        )
    for rank in range(3):
        payload = dict(
            a=versions["owner_a"],
            b=versions["owner_b"],
            rule=rule("avg", "1.50"),
            template=second,
        )
        try:
            cluster.rpc(rank, "prepare", payload)
        except ValueError:
            pass
        else:
            raise AssertionError("node accepted the wrong template version")
    request(an, public + f"/api/batches/{repair}/checks", rule("sum", "1"), 422)
    print(
        "Version pinning, publication permissions, mapping, decimals and maintenance checks PASS",
        flush=True,
    )
    # No trusted client identity on the authenticated control port.
    cfg = configs[0]
    unauthorized = client(root / "p0/ca.crt")
    try:
        request(unauthorized, f"https://{hosts[0]}:{cfg['rpc_ports'][0]}/health", {})
    except OSError:
        pass
    else:
        raise AssertionError("control endpoint accepted anonymous certificate")
    print("Client certificate required PASS", flush=True)
    trust = root / "p1/mpc-ca.crt"
    original = trust.read_bytes()
    other = root.parent / "untrusted"
    generate(other, hosts)
    trust.write_bytes((other / "p1/ca.crt").read_bytes())
    bad = wait_job(bid, request(an, check, rule("count", "2"))["id"])
    assert bad["status"] == "FAILED" and bad["verdict"] is None, bad
    trust.write_bytes(original)
    print("Untrusted MPC peer rejected PASS", flush=True)
    jid = request(an, check, rule("sum", "22"))["id"]
    os.killpg(processes[1].pid, signal.SIGTERM)
    job = wait_job(bid, jid)
    assert job["status"] == "FAILED" and job["verdict"] is None, job
    upload(bid, 0, folder, 503)
    assert state(bid)["inputs"]["owner_a"] == {"receipts": 1, "state": "FAILED"}
    processes[1].wait(timeout=15)
    processes[1] = restart(1)
    for _ in range(100):
        try:
            if request(an, origins[1] + "/ready")["rank"] == 1 and all(
                request(an, public + "/api/state")["nodes"]
            ):
                break
        except OSError:
            pass
        time.sleep(0.2)
    for rank in (0, 1):
        upload(bid, rank, folder)
    job = wait_job(bid, request(an, check, rule("count", "2"))["id"])
    assert job["verdict"] is True and job["status"] == "SUCCEEDED", job
    print("Interrupted job, partial delivery and restart PASS", flush=True)


def main():
    hosts = ["127.0.0.2", "127.0.0.3", "127.0.0.1"]
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "roles"
        generate(root, hosts, offset=680)
        pw = {n: secrets.token_urlsafe(20) for n in ("owner_a", "owner_b", "analyst")}
        pw["admin"] = secrets.token_urlsafe(20)
        with sqlite3.connect(Path(tmp) / "console.sqlite") as db:
            db.execute(
                "CREATE TABLE users(name TEXT PRIMARY KEY,salt BLOB,digest BLOB)"
            )
            salt = secrets.token_bytes(16)
            db.execute(
                "INSERT INTO users VALUES(?,?,?)",
                ("analyst", salt, accounts.password_hash(pw["analyst"], salt)),
            )
        env = dict(
            os.environ,
            CONSOLE_STATE=tmp,
            **{"PASSWORD_" + n.upper(): v for n, v in pw.items()},
        )
        processes = []
        with tempfile.TemporaryFile(mode="w+") as log:
            try:

                def restart(i):
                    return subprocess.Popen(
                        [
                            sys.executable,
                            "-B",
                            "-m",
                            "backend.console.start",
                            "--config",
                            str(root / f"p{i}/config.json"),
                        ],
                        env=env,
                        stdout=log,
                        stderr=log,
                        start_new_session=True,
                    )

                for i in range(3):
                    processes.append(restart(i))
                for rank in range(3):
                    cfg = json.loads((root / f"p{rank}/config.json").read_text())
                    test_client = client(root / "p2/ca.crt")
                    for _ in range(150):
                        if any(p.poll() is not None for p in processes):
                            raise RuntimeError("启动失败")
                        try:
                            with test_client.open(
                                cfg["origins"][rank] + "/", timeout=1
                            ):
                                pass
                        except HTTPError:
                            break
                        except OSError:
                            time.sleep(0.2)
                            continue
                        break
                    else:
                        raise TimeoutError("启动超时")
                with sqlite3.connect(Path(tmp) / "console.sqlite") as db:
                    accounts.create_admin(db, pw["admin"], pw["admin"])
                verify(root, hosts, processes, pw, restart)
            except BaseException:
                log.seek(0)
                print(
                    "\n".join(
                        line
                        for line in log.read().splitlines()
                        if "首次登录" not in line
                    )[-10000:],
                    file=sys.stderr,
                )
                raise
            finally:
                for p in processes:
                    if p.poll() is None:
                        os.killpg(p.pid, signal.SIGTERM)
                for p in processes:
                    try:
                        p.wait(timeout=15)
                    except subprocess.TimeoutExpired:
                        os.killpg(p.pid, signal.SIGKILL)


if __name__ == "__main__":
    main()
