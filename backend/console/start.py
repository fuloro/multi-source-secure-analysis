"""Without arguments run all three roles locally. --config runs exactly one host."""

import argparse
import fcntl
import multiprocessing as mp
import os
from pathlib import Path
import signal
import tempfile
import time
from urllib.parse import urlsplit
from . import cluster


def serve_web(rank):
    import uvicorn
    from .server import web_app, input_app

    endpoint = urlsplit(cluster.origin(rank))
    options = {}
    if endpoint.scheme == "https":
        options = dict(
            ssl_certfile=cluster.cert("node.crt"), ssl_keyfile=cluster.cert("node.key")
        )
    uvicorn.run(
        web_app() if rank == 2 else input_app(("owner_a", "owner_b")[rank]),
        host=endpoint.hostname,
        port=endpoint.port,
        access_log=False,
        log_level="warning",
        **options,
    )


def supervise(children):
    def stop(*_):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop)
    try:
        for child in children:
            child.start()
        while all(p.is_alive() for p in children):
            time.sleep(0.3)
        raise SystemExit("服务退出，请检查节点和端口")
    except KeyboardInterrupt:
        pass
    finally:
        for p in children:
            if p.pid and p.is_alive():
                p.terminate()
        for p in children:
            if p.pid:
                p.join(5)
                if p.is_alive():
                    p.kill()
                    p.join()


def host(config_path):
    from .control import serve

    os.environ["CONSOLE_CONFIG"] = str(config_path)
    cfg = cluster.config()
    rank = cfg["rank"]
    if rank == 2:
        from .server import UI, initialize

        if not (UI / "dist/app.js").exists():
            raise SystemExit("请先构建前端")
        state = Path(
            os.environ.get(
                "CONSOLE_STATE", Path.home() / ".local/state/secrecy-console"
            )
        )
        state.mkdir(parents=True, exist_ok=True)
        lock = (state / "run.lock").open("a")
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        os.environ["CONSOLE_DB"] = str(state / "console.sqlite")
        initialize()
        print("网页入口", cluster.origin(2), flush=True)
    ctx = mp.get_context("spawn")
    supervise(
        [
            ctx.Process(target=serve, args=(rank,)),
            ctx.Process(target=serve_web, args=(rank,)),
        ]
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    os.environ["OPENBLAS_NUM_THREADS"] = "1"
    if args.config:
        host(args.config.resolve())
        return
    with tempfile.TemporaryDirectory(prefix="secrecy-hosts-") as temp:
        root = Path(temp) / "roles"
        cluster.generate(root, ["127.0.0.2", "127.0.0.3", "127.0.0.1"], local=True)
        ctx = mp.get_context("spawn")
        supervise(
            [
                ctx.Process(target=host, args=(root / f"p{i}" / "config.json",))
                for i in range(3)
            ]
        )


if __name__ == "__main__":
    main()
