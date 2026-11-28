"""Qualify public shapes on three separate BRPC/TLS ranks; synthetic inputs only."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import platform
import resource
import subprocess
import sys
import tempfile
import time
import uuid
from . import cluster, compute, templates


def trial(root, cap, case, repeat):
    ids = list(range(1, cap + 1))
    left = [] if case == "empty" else [{"id": i, "group": 1 + i % 2} for i in ids]
    right = (
        []
        if case == "empty"
        else [
            {
                "id": (
                    1 if case == "high_match" else i + cap if case == "disjoint" else i
                ),
                "value": i * 11,
            }
            for i in ids
        ]
    )
    a = compute.split_columns(left, "id", "group", cap)
    b = compute.split_columns(right, "id", "value", cap)
    spec = templates.seal(
        "benchmark",
        1,
        templates.definition(
            dict(
                name="测量",
                object_label="对象",
                group_label="类别",
                groups=["甲", "乙"],
                value_label="量",
                unit="件",
                precision=0,
                maximum="10000",
                capacity=cap,
                metrics=list(templates.METRICS),
            ),
            (4, 8, 16),
        ),
    )
    metric = ("avg", "sum", "count", "avg", "sum")[repeat]
    vals = [
        r["value"]
        for item in left
        for r in right
        if item["id"] == r["id"] and item["group"] == 2
    ]
    threshold = cap if metric == "count" else 20 if repeat % 2 == 0 else 400
    expected = bool(vals) and (
        len(vals) >= threshold
        if metric == "count"
        else sum(vals) > threshold * (len(vals) if metric == "avg" else 1)
    )
    body = dict(
        job=uuid.uuid4().hex,
        template=spec,
        rule=dict(metric=metric, group=2, threshold=str(threshold)),
    )

    def rank_run(i):
        start = time.monotonic()
        p = subprocess.run(
            [sys.executable, "-B", "-m", "backend.console.benchmark", "--worker"],
            input=json.dumps([i, body, a[i] + b[i]]),
            capture_output=True,
            text=True,
            timeout=30,
            check=True,
            env=dict(os.environ, CONSOLE_CONFIG=str(root / f"p{i}/config.json")),
        )
        share, rss = json.loads(p.stdout)
        return share, rss, time.monotonic() - start

    from spu import Io

    with ThreadPoolExecutor(3) as pool:
        result = list(pool.map(rank_run, range(3)))
    output = Io(3, compute.runtime_config()).reconstruct(
        [compute.unpack(r[0]) for r in result]
    )
    return dict(
        pass_check=bool(output) == expected,
        metric=metric,
        seconds=round(max(r[2] for r in result), 3),
        peak_rank_mib=round(max(r[1] for r in result) / 1024, 1),
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--worker", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.worker:
        share = compute.node_compute(*json.load(sys.stdin))
        print(json.dumps([share, resource.getrusage(resource.RUSAGE_SELF).ru_maxrss]))
        return
    os.environ["OPENBLAS_NUM_THREADS"] = "1"
    from importlib.metadata import version

    report = dict(
        platform=platform.platform(),
        cpu=next(
            (
                v.split(":", 1)[1].strip()
                for v in Path("/proc/cpuinfo").read_text().splitlines()
                if v.startswith("model name")
            ),
            "unknown",
        ),
        python=platform.python_version(),
        spu=version("spu"),
        runs=[],
    )
    with tempfile.TemporaryDirectory() as work:
        root = Path(work) / "roles"
        cluster.generate(root, ["127.0.0.2", "127.0.0.3", "127.0.0.1"], offset=1600)
        for cap in (8, 16):
            for case in ("empty", "full", "disjoint", "high_match"):
                for repeat in range(5):
                    try:
                        record = trial(root, cap, case, repeat)
                    except (subprocess.SubprocessError, ValueError) as exc:
                        record = dict(pass_check=False, error=type(exc).__name__)
                    report["runs"].append(
                        dict(capacity=cap, case=case, run=repeat + 1, **record)
                    )
                    args.output.write_text(
                        json.dumps(report, ensure_ascii=False, indent=2) + "\n"
                    )
                print(cap, case, "finished", flush=True)


if __name__ == "__main__":
    main()
