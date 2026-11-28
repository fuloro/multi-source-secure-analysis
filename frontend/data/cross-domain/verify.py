"""Run from the project root with Python 3.11. --mpc uses an isolated WSL cluster."""
import argparse
import csv
import json
import os
from decimal import Decimal
from pathlib import Path
import secrets
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time

ROOT = Path.cwd()
DATA = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from backend.console import rules, templates


def read(path):
    return path.read_text(encoding="utf-8-sig")


def read_scenarios():
    for path in sorted(DATA.glob("*/scenario.json")):
        yield path.parent, json.loads(read(path))


def baseline(folder, case):
    spec = templates.definition(case["definition"])
    with sqlite3.connect(":memory:") as db:
        db.execute("CREATE TABLE a(id INTEGER PRIMARY KEY, grp TEXT)")
        db.execute("CREATE TABLE b(rid INTEGER PRIMARY KEY, id INTEGER, amount INTEGER)")
        for side, left, mapping in zip(("a", "b"), (True, False), case["mapping"]):
            raw = read(folder / f"owner_{side}.csv")
            templates.parse_input(raw, spec, left, mapping)
            for row in csv.DictReader(raw.splitlines()):
                obj = int(row[mapping["subject"]])
                if left:
                    db.execute("INSERT INTO a VALUES(?,?)", (obj, row[mapping["group"]]))
                else:
                    amount = Decimal(row[mapping["value"]]) * 10**spec["precision"]
                    db.execute("INSERT INTO b VALUES(?,?,?)", (int(row[mapping["record"]]), obj, int(amount)))
        for check in case["checks"]:
            rule = {k: check[k] for k in ("group", "metric", "threshold")}
            rules.validate(rule, spec)
            n, total = db.execute("SELECT count(*),coalesce(sum(amount),0) FROM a JOIN b USING(id) WHERE grp=?",
                                  (spec["groups"][rule["group"]-1],)).fetchone()
            threshold = Decimal(rule["threshold"])
            if rule["metric"] == "count":
                actual = n >= threshold
            else:
                boundary = threshold * 10**spec["precision"]
                actual = n > 0 and total > boundary * (n if rule["metric"] == "avg" else 1)
            if actual != check["expected"]:
                raise ValueError(f'{check["id"]}: SQL={actual}, expected={check["expected"]}')


def invalid_inputs():
    ref = json.loads(read(DATA / "education/scenario.json"))
    for test in json.loads(read(DATA / "invalid/cases.json")):
        left = test["side"] == "a"
        try:
            templates.parse_input(read(DATA / test["path"]), ref["definition"], left, ref["mapping"][0 if left else 1])
        except ValueError as exc:
            print(test["path"], str(exc))
        else:
            raise ValueError("Unexpectedly accepted " + test["path"])


def run_mpc():
    from backend.console.verify_web import client, request, generate

    with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryFile() as log:
        root = Path(tmp) / "roles"
        generate(root, ["127.0.0.2","127.0.0.3","127.0.0.1"], offset=2180)
        cfg = json.loads(read(root / "p2/config.json"))
        public = cfg["origins"][2]
        pw = {role: secrets.token_urlsafe(20) for role in ("analyst","owner_a","owner_b")}
        env = dict(os.environ, CONSOLE_STATE=tmp, **{"PASSWORD_"+k.upper():v for k,v in pw.items()})
        procs = []
        try:
            for i in range(3):
                procs.append(subprocess.Popen([sys.executable,"-B","-m","backend.console.start","--config",str(root/f"p{i}/config.json")],
                                              env=env, stdout=log, stderr=log, start_new_session=True))
            peers = {role:client(root/"p2/ca.crt") for role in pw}
            analyst = peers["analyst"]
            for url in cfg["origins"]:
                for _ in range(150):
                    if any(p.poll() is not None for p in procs):
                        raise RuntimeError("临时节点启动失败，请检查测试端口")
                    try:
                        request(analyst,url+"/ready")
                        break
                    except OSError:
                        time.sleep(.2)
                else:
                    raise TimeoutError(url)
            for role, password in pw.items():
                request(peers[role],public+"/api/login",dict(username=role,password=password))
            for folder, case in read_scenarios():
                spec = request(analyst,public+"/api/templates",{"definition":case["definition"]})
                batch = request(analyst,public+"/api/batches",dict(scenario=spec["digest"],owner_a="owner_a",owner_b="owner_b"))["id"]
                url = public+"/api/batches/"+batch
                for role,mapping in zip(("owner_a","owner_b"),case["mapping"]):
                    ticket = request(peers[role],url+"/upload-ticket",{})
                    request(peers[role],ticket["url"],dict(csv=read(folder/(role+".csv")),mapping=mapping,digest=spec["digest"]),
                            headers={"Authorization":"Bearer "+ticket["token"]})
                for check in case["checks"]:
                    rule = {k:check[k] for k in ("group","metric","threshold")}
                    jid = request(analyst,url+"/checks",rule)["id"]
                    deadline = time.monotonic()+90
                    while time.monotonic()<deadline:
                        batches = request(analyst,public+"/api/state")["batches"]
                        job = next(b for b in batches if b["id"]==batch)["job"]
                        if job and job["id"]==jid and job["status"] in ("SUCCEEDED","FAILED"):
                            if job["status"]!="SUCCEEDED" or job["verdict"] is not check["expected"]:
                                raise ValueError((check["id"],job))
                            print("MPC PASS",check["id"],job["verdict"],flush=True)
                            break
                        time.sleep(.3)
                    else:
                        raise TimeoutError(check["id"])
        finally:
            for p in procs:
                if p.poll() is None:
                    os.killpg(p.pid,signal.SIGTERM)
            for p in procs:
                try:
                    p.wait(15)
                except subprocess.TimeoutExpired:
                    os.killpg(p.pid,signal.SIGKILL)
                    p.wait()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--mpc",action="store_true")
    args = parser.parse_args()
    for folder, case in read_scenarios():
        baseline(folder,case)
        print("SQL PASS",folder.name,len(case["checks"]),flush=True)
    invalid_inputs()
    if args.mpc:
        run_mpc()
