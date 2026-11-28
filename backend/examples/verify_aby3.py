"""ABY3 local three-process smoke test. Synthetic data only, no TLS deployment claim.

Run in the SPU virtual environment: python verify_aby3.py
The test driver represents synthetic input owners and the authorized result learner.
Each spawned worker receives only its own input shares; no intermediate reveal.
"""
import json
import multiprocessing as mp
import os
import queue
import socket
import time
import traceback


def pack_share(value):
    return (value.meta, list(value.share_chunks))


def worker(rank, addresses, executable_bytes, input_payloads, results, audit_dir=None, audit_options=None):
    try:
        if audit_dir:
            from pathlib import Path
            log_path = Path(audit_dir) / f'party-{rank}.log'
            fd = os.open(str(log_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            os.dup2(fd, 1)
            os.dup2(fd, 2)
            os.close(fd)
        import spu
        import spu.libspu as lib

        config = lib.RuntimeConfig(protocol=lib.ProtocolKind.ABY3, field=lib.FieldType.FM64)
        config.max_concurrency = 1
        audit_options = audit_options or {}
        if 'public_seed' in audit_options:
            # HAL public randomness only; MPC PrgState uses a separate seed.
            config.public_random_seed = audit_options['public_seed']
        if audit_options.get('network_sort'):
            config.sort_method = type(config.sort_method)(3)
        if audit_dir:
            config.enable_hal_profile = True
            config.enable_pphlo_profile = True
            config.experimental_enable_inter_op_par = False
            config.experimental_enable_intra_op_par = False
        desc = lib.link.Desc()
        desc.id = 'secrecy-aby3-smoke'
        for i, address in enumerate(addresses):
            desc.add_party(f'party_{i}', address)
        link = lib.link.create_brpc(desc, rank)
        runtime = spu.Runtime(link, config)
        executable = lib.Executable()
        executable.ParseFromString(executable_bytes)
        for name, payload in zip(executable.input_names, input_payloads):
            share = lib.Share()
            share.meta, share.share_chunks = payload
            runtime.set_var(name, share)
        if audit_options.get('pre_barrier'):
            link.barrier()
        runtime.run(executable)
        outputs = [pack_share(runtime.get_var(name)) for name in executable.output_names]
        link.barrier()
        link.stop_link()
        results.put({'rank': rank, 'pid': os.getpid(), 'outputs': outputs,
                     'input_share_bytes': [sum(map(len, p[1])) for p in input_payloads],
                     'output_share_bytes': [sum(map(len, p[1])) for p in outputs]})
    except BaseException:
        results.put({'rank': rank, 'error': traceback.format_exc()})


def main():
    import numpy as np
    import jax.numpy as jnp
    import spu
    import spu.libspu as lib
    from spu.utils import frontend
    from importlib.metadata import version

    def computation(x, y):
        return x + y, x * y, jnp.sum(x * y)

    x = np.array([1, -2, 0, 7], dtype=np.int32)
    y = np.array([3, 4, -5, 2], dtype=np.int32)
    expected = (x + y, x * y, np.sum(x * y))
    executable, _ = frontend.compile(
        frontend.Kind.JAX, computation, (x, y), {}, ['x', 'y'],
        [lib.Visibility.VIS_SECRET, lib.Visibility.VIS_SECRET],
        lambda values: [f'output_{i}' for i in range(len(values))],
    )
    config = lib.RuntimeConfig(protocol=lib.ProtocolKind.ABY3, field=lib.FieldType.FM64)
    io = spu.Io(3, config)
    inputs = [io.make_shares(value, lib.Visibility.VIS_SECRET) for value in (x, y)]
    sockets = [socket.socket() for _ in range(3)]
    try:
        for sock in sockets:
            sock.bind(('127.0.0.1', 0))
        addresses = [f'127.0.0.1:{sock.getsockname()[1]}' for sock in sockets]
    finally:
        for sock in sockets:
            sock.close()
    ctx = mp.get_context('spawn')
    results = ctx.Queue()
    processes = [ctx.Process(target=worker, args=(
        rank, addresses, executable.SerializeToString(),
        [pack_share(value[rank]) for value in inputs], results,
    )) for rank in range(3)]
    started = time.monotonic()
    try:
        for process in processes:
            process.start()
        messages = []
        deadline = time.monotonic() + 90
        while len(messages) < 3:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError('ABY3 workers exceeded 90 seconds')
            try:
                message = results.get(timeout=min(remaining, 1))
            except queue.Empty:
                if any(p.exitcode not in (None, 0) for p in processes):
                    raise RuntimeError(f'Worker exited: {[p.exitcode for p in processes]}')
                continue
            if 'error' in message:
                raise RuntimeError(f"Party {message['rank']} failed:\n{message['error']}")
            messages.append(message)
        for process in processes:
            process.join(timeout=10)
            if process.exitcode != 0:
                raise RuntimeError(f'Worker did not exit cleanly: {process.exitcode}')
        messages.sort(key=lambda message: message['rank'])
        assert len({message['pid'] for message in messages}) == 3
        actual = []
        for index, reference in enumerate(expected):
            shares = []
            for message in messages:
                share = lib.Share()
                share.meta, share.share_chunks = message['outputs'][index]
                shares.append(share)
            restored = io.reconstruct(shares)
            np.testing.assert_array_equal(restored, reference)
            actual.append(np.asarray(restored).tolist())
        print(json.dumps({
            'status': 'PASS', 'spu': version('spu'), 'protocol': 'ABY3',
            'field': 'FM64', 'input_visibility': 'SECRET', 'parties': 3,
            'worker_pids': [m['pid'] for m in messages], 'transport': 'local TCP/brpc',
            'restored_add_multiply_dot': actual,
            'elapsed_seconds': round(time.monotonic() - started, 3),
            'limitations': 'Synthetic driver holds all original inputs; one-host lab, not independent security domains; no TLS configured.',
        }, ensure_ascii=False, indent=2))
    finally:
        for process in processes:
            if process.is_alive():
                process.terminate()
                process.join(timeout=5)
        results.close()


if __name__ == '__main__':
    main()
