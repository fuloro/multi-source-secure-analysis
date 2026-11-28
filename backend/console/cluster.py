"""Three role bundles, mutually authenticated control requests and browser endpoints."""

import argparse
from functools import lru_cache
import http.client
import ipaddress
import json
import os
from pathlib import Path
import shutil
import ssl
import subprocess
import tempfile


@lru_cache
def config():
    return json.loads(Path(os.environ["CONSOLE_CONFIG"]).read_text())


def cert(name):
    return str(Path(os.environ["CONSOLE_CONFIG"]).parent / name)


def origin(rank):
    return config()["origins"][rank]


def peer_rank(sock):
    subject = dict(item for group in sock.getpeercert()["subject"] for item in group)
    return ("P0", "P1", "P2").index(subject.get("commonName"))


@lru_cache
def client_context():
    ctx = ssl.create_default_context(cafile=cert("ca.crt"))
    ctx.load_cert_chain(cert("node.crt"), cert("node.key"))
    return ctx


def rpc(rank, action, body=None, timeout=8):
    cfg = config()
    client = http.client.HTTPSConnection(
        cfg["hosts"][rank],
        cfg["rpc_ports"][rank],
        context=client_context(),
        timeout=timeout,
    )
    try:
        client.connect()
        if peer_rank(client.sock) != rank:
            raise ssl.SSLError("节点身份不符")
        client.request(
            "POST",
            "/" + action,
            json.dumps(body or {}).encode(),
            {"Content-Type": "application/json"},
        )
        reply = client.getresponse()
        data = json.loads(reply.read(131072))
        if reply.status != 200:
            raise ValueError(data.get("detail", "节点拒绝请求"))
        return data
    finally:
        client.close()


def node_status():
    from concurrent.futures import ThreadPoolExecutor

    def online(rank):
        try:
            return rpc(rank, "health", timeout=1)["rank"] == rank
        except (OSError, ValueError, http.client.HTTPException):
            return False

    with ThreadPoolExecutor(3) as pool:
        return list(pool.map(online, range(3)))


def generate(directory, hosts, local=False, offset=0):
    hosts = [str(ipaddress.IPv4Address(h)) for h in hosts]
    if len(set(hosts)) != 3:
        raise ValueError("三个节点需要三个独立地址")
    if local and not all(ipaddress.ip_address(h).is_loopback for h in hosts):
        raise ValueError("本地演示模式仅允许回环地址")
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)

    def openssl(*args):
        subprocess.run(
            ["openssl", *map(str, args)],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )

    with tempfile.TemporaryDirectory() as work:
        ca = Path(work)
        openssl(
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "365",
            "-subj",
            "/CN=Secrecy demo CA",
            "-addext",
            "basicConstraints=critical,CA:TRUE",
            "-keyout",
            ca / "ca.key",
            "-out",
            ca / "ca.crt",
        )
        origins = [
            f"{'http' if local else 'https'}://{'127.0.0.1' if local else hosts[i]}:{9020 + (i + 1) % 3 + offset}"
            for i in range(3)
        ]
        for i in range(3):
            folder = directory / f"p{i}"
            folder.mkdir(mode=0o700)
            shutil.copyfile(ca / "ca.crt", folder / "ca.crt")
            shutil.copyfile(ca / "ca.crt", folder / "mpc-ca.crt")
            openssl(
                "req",
                "-new",
                "-newkey",
                "rsa:2048",
                "-nodes",
                "-subj",
                f"/CN=P{i}",
                "-keyout",
                folder / "node.key",
                "-out",
                ca / "node.csr",
            )
            (ca / "ext").write_text(
                f"subjectAltName=IP:{hosts[i]}\nextendedKeyUsage=serverAuth,clientAuth\nbasicConstraints=CA:FALSE\n"
            )
            openssl(
                "x509",
                "-req",
                "-in",
                ca / "node.csr",
                "-CA",
                ca / "ca.crt",
                "-CAkey",
                ca / "ca.key",
                "-set_serial",
                str(i + 2),
                "-days",
                "365",
                "-extfile",
                ca / "ext",
                "-out",
                folder / "node.crt",
            )
            (folder / "node.key").chmod(0o600)
            cfg = dict(
                rank=i,
                hosts=hosts,
                origins=origins,
                rpc_ports=[19300 + offset + n for n in range(3)],
                mpc_ports=[19270 + offset + n for n in range(3)],
            )
            (folder / "config.json").write_text(json.dumps(cfg, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="生成三个独立角色包；每台主机仅分发自己的目录"
    )
    parser.add_argument("directory", type=Path)
    parser.add_argument("hosts", nargs=3)
    args = parser.parse_args()
    os.umask(0o077)
    generate(args.directory, args.hosts)
