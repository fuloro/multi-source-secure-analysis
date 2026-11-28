"""Small synthetic Join test on three ABY3 processes; not a production API.

Only this standalone test releases the Join result. A later Join->Group-By
pipeline must retain the entire intermediate relation as secret shares.
"""
import multiprocessing as mp
import queue
import socket
import time
import json
from verify_aby3 import worker, pack_share


def join_kernel(left, right, left_valid, right_valid):
    """Two int32 columns per input: key and payload. Fixed n*m capacity."""
    import jax.numpy as jnp
    n, m = left.shape[0], right.shape[0]
    valid = ((left[:, 0, None] == right[None, :, 0])
             & left_valid[:, None] & right_valid[None, :])
    key = jnp.broadcast_to(left[:, 0, None], (n, m))
    a = jnp.broadcast_to(left[:, 1, None], (n, m))
    b = jnp.broadcast_to(right[None, :, 1], (n, m))
    values = jnp.stack((key, a, b), axis=-1)
    # Mask invalid payload before this standalone test's final reconstruction.
    return jnp.where(valid[..., None], values, 0).reshape((n*m, 3)), valid.reshape((n*m,))


def execute(args, kernel=join_kernel, audit_dir=None, audit_options=None):
    import spu
    import spu.libspu as lib
    from spu.utils import frontend
    executable, _ = frontend.compile(
        frontend.Kind.JAX, kernel, args, {},
        ['left', 'right', 'left_valid', 'right_valid'],
        [lib.Visibility.VIS_SECRET]*4,
        lambda outputs: [f'out_{i}' for i in range(len(outputs))],
    )
    io = spu.Io(3, lib.RuntimeConfig(protocol=lib.ProtocolKind.ABY3, field=lib.FieldType.FM64))
    shared = [io.make_shares(arg, lib.Visibility.VIS_SECRET) for arg in args]
    sockets = [socket.socket() for _ in range(3)]
    try:
        for sock in sockets: sock.bind(('127.0.0.1', 0))
        addresses = [f'127.0.0.1:{sock.getsockname()[1]}' for sock in sockets]
    finally:
        for sock in sockets: sock.close()
    ctx = mp.get_context('spawn')
    results = ctx.Queue()
    jobs = [ctx.Process(target=worker, args=(
        rank, addresses, executable.SerializeToString(),
        [pack_share(value[rank]) for value in shared], results, audit_dir, audit_options,
    )) for rank in range(3)]
    try:
        for job in jobs: job.start()
        messages = []
        deadline = time.monotonic() + 90
        while len(messages) < 3:
            remaining = deadline-time.monotonic()
            if remaining <= 0: raise TimeoutError('Join test timed out')
            try: message = results.get(timeout=min(remaining, 1))
            except queue.Empty:
                if any(job.exitcode not in (None, 0) for job in jobs):
                    raise RuntimeError(f'Worker failure: {[j.exitcode for j in jobs]}')
                continue
            if 'error' in message: raise RuntimeError(message['error'])
            messages.append(message)
        for job in jobs:
            job.join(timeout=10)
            if job.exitcode != 0: raise RuntimeError(f'Worker exit {job.exitcode}')
        messages.sort(key=lambda message: message['rank'])
        assert len({message['pid'] for message in messages}) == 3
        outputs = []
        for index in range(2):
            shares = []
            for message in messages:
                share = lib.Share()
                share.meta, share.share_chunks = message['outputs'][index]
                shares.append(share)
            outputs.append(io.reconstruct(shares))
        if audit_dir:
            import hashlib
            return outputs, {'executable_sha256': hashlib.sha256(executable.code).hexdigest(),
                             'parties': [{k:v for k,v in msg.items() if k != 'outputs'} for msg in messages]}
        return outputs
    finally:
        for job in jobs:
            if job.is_alive(): job.terminate(); job.join(timeout=5)
        results.close()


def main():
    import numpy as np
    from importlib.metadata import version
    cases = [
        ('unique', [[1,10],[2,20],[3,30]], [[2,200],[3,300],[4,400]], [1,1,1], [1,1,1], 2),
        ('duplicates_2x3', [[2,10],[2,-20],[5,50]], [[2,100],[2,200],[2,300],[6,600]], [1,1,1], [1,1,1,1], 6),
        ('no_match', [[1,10],[2,20]], [[3,30],[4,40]], [1,1], [1,1], 0),
        ('padding_and_real_zero_key', [[0,-10],[2,20],[0,999]], [[0,100],[0,888],[2,200]], [1,1,0], [1,0,1], 2),
        ('all_invalid', [[0,999],[2,999]], [[0,100],[2,200]], [0,0], [1,1], 0),
    ]
    for name, left, right, lv, rv, expected_count in cases:
        print(f'RUN {name}', flush=True)
        args = (np.asarray(left,dtype=np.int32), np.asarray(right,dtype=np.int32),
                np.asarray(lv,dtype=np.bool_), np.asarray(rv,dtype=np.bool_))
        n, m = len(left), len(right)
        ref_values = np.zeros((n*m,3),dtype=np.int32)
        ref_valid = np.zeros(n*m,dtype=np.bool_)
        for i in range(n):
            for j in range(m):
                if lv[i] and rv[j] and left[i][0] == right[j][0]:
                    ref_valid[i*m+j] = True
                    ref_values[i*m+j] = [left[i][0],left[i][1],right[j][1]]
        assert int(ref_valid.sum()) == expected_count
        values, valid = execute(args)
        np.testing.assert_array_equal(values, ref_values)
        np.testing.assert_array_equal(valid, ref_valid)
        assert values.shape == (n*m,3) and valid.shape == (n*m,)
        print(json.dumps({'case':name,'status':'PASS','public_capacity':n*m,
                          'synthetic_final_match_count':int(valid.sum()),
                          'synthetic_final_rows':values[valid].tolist()}),flush=True)
    print(json.dumps({'status':'PASS','cases':len(cases),'spu':version('spu'),
                      'protocol':'ABY3','field':'FM64','parties':3}),flush=True)


if __name__ == '__main__':
    main()
