"""Only the final scalar predicate leaves a node as an output share."""

from base64 import b64encode, b64decode
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from . import cluster
from .rules import validate
from .templates import check


def runtime_config():
    import spu.libspu as lib

    cfg = lib.RuntimeConfig(protocol=lib.ProtocolKind.ABY3, field=lib.FieldType.FM64)
    cfg.max_concurrency = 1
    return cfg


def pack(share):
    return [b64encode(x).decode("ascii") for x in [share.meta, *share.share_chunks]]


def unpack(data):
    import spu.libspu as lib

    meta, *chunks = [b64decode(s, validate=True) for s in data]
    share = lib.Share()
    share.meta, share.share_chunks = meta, chunks
    return share


def split_columns(rows, subject, field, capacity):
    import numpy as np
    import spu
    import spu.libspu as lib

    pad = [0] * (capacity - len(rows))
    columns = [[r[c] for r in rows] + pad for c in (subject, field)] + [
        [1] * len(rows) + pad
    ]
    io = spu.Io(3, runtime_config())
    shares = [
        io.make_shares(np.array(x, np.int32), lib.Visibility.VIS_SECRET)
        for x in columns
    ]
    return [[pack(col[i]) for col in shares] for i in range(3)]


@lru_cache(maxsize=12)
def program(metric, group, threshold, capacity):
    import numpy as np
    import jax.numpy as jnp
    import spu.libspu as lib
    from spu.utils import frontend
    from backend.application.pipeline import load_adapter

    adapter = load_adapter()

    def kernel(*args):
        batch = adapter.secure_join_kernel(*args)
        common = adapter.groupby_common(*batch)
        selected = (common.valid_out != 0) & (common.keys_out == group)
        count = adapter.count_from_common(common)
        if metric == "count":
            condition = count >= threshold
        else:
            total = adapter.sum_from_common(common)
            # Public worst case: the template bounds every product and sum to signed int32.
            boundary = count * threshold if metric == "avg" else threshold
            condition = total > boundary
        return jnp.any(selected & condition)

    exe, _ = frontend.compile(
        frontend.Kind.JAX,
        kernel,
        tuple(np.zeros(capacity, np.int32) for _ in range(6)),
        {},
        ["li", "lg", "lv", "ri", "ra", "rv"],
        [lib.Visibility.VIS_SECRET] * 6,
        lambda _: ["verdict"],
    )
    return exe


def node_compute(rank, body, inputs):
    import spu
    import spu.libspu as lib

    template = check(body["template"])
    metric, group, threshold = validate(body["rule"], template)
    exe = program(metric, group, threshold, template["capacity"])
    cfg = cluster.config()
    desc = lib.link.Desc()
    desc.id = body["job"]
    desc.recv_timeout_ms = 12000
    desc.connect_retry_times = 12
    desc.connect_retry_interval_ms = 500
    desc.enable_ssl = True
    for opts in (desc.server_ssl_opts, desc.client_ssl_opts):
        opts.cert.certificate_path = cluster.cert("node.crt")
        opts.cert.private_key_path = cluster.cert("node.key")
        opts.verify.ca_file_path = cluster.cert("mpc-ca.crt")
        opts.verify.verify_depth = 2
    for i, host in enumerate(cfg["hosts"]):
        desc.add_party(f"p{i}", f"{host}:{cfg['mpc_ports'][i]}")
    link = lib.link.create_brpc(desc, rank)
    try:
        vm = spu.Runtime(link, runtime_config())
        for name, share in zip(exe.input_names, inputs, strict=True):
            vm.set_var(name, unpack(share))
        vm.run(exe)
        out = pack(vm.get_var("verdict"))
        link.barrier()
        return out
    finally:
        link.stop_link()


def execute(job, a, b, template, rule):
    import spu

    payload = dict(job=job, a=a, b=b, template=template, rule=rule)
    with ThreadPoolExecutor(3) as pool:
        # Every rank acknowledges the same public definition before entering the collective.
        list(pool.map(lambda i: cluster.rpc(i, "prepare", payload), range(3)))
        outputs = list(
            pool.map(lambda i: cluster.rpc(i, "check", payload, timeout=75), range(3))
        )
    verdict = spu.Io(3, runtime_config()).reconstruct([unpack(s) for s in outputs])
    if verdict.shape != () or verdict.dtype.kind != "b":
        raise ValueError("节点输出格式异常")
    return bool(verdict)


def isolated_check(rank, body, inputs):
    """A failed network collective must release its ports and its node's run lock."""
    import subprocess
    import sys
    import json
    import os

    env = dict(os.environ, MPC_PARENT=str(os.getpid()))
    child = subprocess.run(
        [sys.executable, "-B", "-m", "backend.console.compute"],
        input=json.dumps([rank, body, inputs]),
        text=True,
        stdout=subprocess.PIPE,
        timeout=30,
        check=True,
        env=env,
    )
    return json.loads(child.stdout)


if __name__ == "__main__":
    import ctypes
    import json
    import os
    import signal
    import sys

    # On Linux a rank must stop if its supervising control service is terminated.
    if ctypes.CDLL(None, use_errno=True).prctl(
        1, signal.SIGKILL, 0, 0, 0
    ) != 0 or os.getppid() != int(os.environ["MPC_PARENT"]):
        sys.exit(1)
    print(json.dumps(node_compute(*json.load(sys.stdin))))
