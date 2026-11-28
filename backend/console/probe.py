"""Check the public listeners and mutual TLS identity from one configured host."""

import argparse
import json
import os
import ssl
from urllib.request import HTTPSHandler, ProxyHandler, build_opener
from pathlib import Path
from . import cluster


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("config", type=Path)
    args = parser.parse_args()
    os.environ["CONSOLE_CONFIG"] = str(args.config.resolve())
    client = build_opener(
        ProxyHandler({}),
        HTTPSHandler(context=ssl.create_default_context(cafile=cluster.cert("ca.crt"))),
    )
    failed = False
    for rank in range(3):
        try:
            control = cluster.rpc(rank, "health", timeout=3)
            with client.open(cluster.origin(rank) + "/ready", timeout=3) as res:
                web = json.load(res)
            if control != {"rank": rank} or web != {"rank": rank}:
                raise ValueError("节点编号有误")
            print(f"P{rank}  网页服务和双向认证控制接口就绪")
        except (OSError, ValueError) as exc:
            failed = True
            print(f"P{rank}  连接失败：{exc}")
    raise SystemExit(int(failed))


if __name__ == "__main__":
    main()
