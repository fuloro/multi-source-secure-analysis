"""Isolate secret boolean-to-arithmetic conversion; no Join or sort or division."""
from pathlib import Path
from verify_join import execute


def conversion(left, right, lv, rv):
    import jax.numpy as jnp
    # A comparison followed by integer reduction forces mixed-mode conversion;
    # casting an input boolean alone can be optimized to a no-communication view.
    bits = left[:, 0] < right[:, 0]
    return jnp.sum(bits.astype(jnp.int32)), jnp.sum((~bits).astype(jnp.int32))


if __name__ == '__main__':
    import numpy as np
    base = Path(__file__).resolve().parents[2]/'docs/metadata-diagnosis'
    for repeat in range(2):
        for value in (False, True):
            folder=base/f'b2a-forced-{repeat}-{int(value)}'
            folder.mkdir(parents=True,exist_ok=True)
            masks=np.full(3,value,dtype=np.bool_)
            left=np.full((3,2),0 if value else 1,dtype=np.int32)
            right=np.full((3,2),1 if value else 0,dtype=np.int32)
            (x,y),audit=execute((left,right,masks,masks),kernel=conversion,audit_dir=str(folder),audit_options={'pre_barrier':True})
            np.testing.assert_array_equal(x,3 if value else 0)
            np.testing.assert_array_equal(y,0 if value else 3)
            print(f'PASS B2A repeat={repeat} value={value}',flush=True)
