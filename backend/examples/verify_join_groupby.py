"""ABY3 Join->Group-By: recover ONLY final aggregates on synthetic data.

Left columns: id, group_key. Right columns: id, amount (int32).
Public input capacities; arbitrary int32 group keys; no NULL semantics.
Quadratic grouping baseline, not the paper's optimized sort/odd-even algorithm.
"""
import json
from verify_join import join_kernel, execute


def pipeline(left, right, left_valid, right_valid):
    import jax.numpy as jnp
    from jax import lax
    joined, valid = join_kernel(left, right, left_valid, right_valid)
    groups, amounts = joined[:, 1], joined[:, 2]
    k = groups.shape[0]
    same = (groups[:, None] == groups[None, :]) & valid[None, :]
    counts = jnp.sum(same.astype(jnp.int32), axis=1)
    sums = jnp.sum(jnp.where(same, amounts[None, :], 0), axis=1)
    earlier = jnp.arange(k)[None, :] < jnp.arange(k)[:, None]
    representative = valid & ~jnp.any(same & earlier, axis=1)
    # Safe denominator also for invalid/empty groups; no secret-dependent branch.
    means = sums.astype(jnp.float32) / jnp.maximum(counts, 1).astype(jnp.float32)
    out_key = jnp.where(representative, groups, 0)
    out_count = jnp.where(representative, counts, 0)
    out_sum = jnp.where(representative, sums, 0)
    out_mean = jnp.where(representative, means, 0.)
    # Canonicalize final output under MPC; do not expose representative positions.
    invalid, key, count, total, mean = lax.sort(
        (1-representative.astype(jnp.int32), out_key, out_count, out_sum, out_mean),
        dimension=0, num_keys=2, is_stable=True,
    )
    # These are the ONLY two program outputs. Joined rows/validity never leave it.
    return jnp.stack((key, count, total, 1-invalid), axis=1), mean


def reference(left, right, lv, rv):
    acc = {}
    for i, (identifier, group) in enumerate(left):
        for j, (other, amount) in enumerate(right):
            if lv[i] and rv[j] and identifier == other:
                count, total = acc.get(group, (0,0))
                acc[group] = (count+1,total+amount)
    return [(key,count,total,total/count) for key,(count,total) in sorted(acc.items())]


def main():
    import numpy as np
    from importlib.metadata import version
    cases = [
        ('unique_multigroup', [[1,10],[2,10],[3,20]], [[1,2],[2,5],[3,-4],[4,999]], [1,1,1], [1,1,1,1]),
        ('duplicate_multiplicity', [[2,7],[2,7],[5,-3]], [[2,1],[2,2],[2,5],[5,-4]], [1,1,1], [1,1,1,1]),
        ('no_match', [[1,0],[2,9]], [[3,1],[4,2]], [1,1], [1,1]),
        ('padding_real_zero_key', [[0,0],[2,-3],[0,999]], [[0,5],[0,999],[2,-2]], [1,1,0], [1,0,1]),
        ('all_invalid', [[0,1],[2,2]], [[0,100],[2,200]], [0,0], [1,1]),
        ('fractional_negative_mean', [[1,-7]], [[1,-1],[1,-2],[1,-5]], [1], [1,1,1]),
    ]
    for name,left,right,lv,rv in cases:
        print(f'RUN {name}',flush=True)
        args = (np.asarray(left,dtype=np.int32),np.asarray(right,dtype=np.int32),
                np.asarray(lv,dtype=np.bool_),np.asarray(rv,dtype=np.bool_))
        expected = reference(left,right,lv,rv)
        table,means = execute(args,kernel=pipeline)
        capacity = len(left)*len(right)
        assert table.shape == (capacity,4) and means.shape == (capacity,)
        expected_table = np.zeros((capacity,4),dtype=np.int32)
        expected_mean = np.zeros(capacity,dtype=np.float32)
        for i,(key,count,total,mean) in enumerate(expected):
            expected_table[i] = [key,count,total,1]
            expected_mean[i] = mean
        np.testing.assert_array_equal(table,expected_table)
        np.testing.assert_allclose(means,expected_mean,rtol=1e-3,atol=1e-3)
        rows = [{'group':int(row[0]),'count':int(row[1]),'sum':int(row[2]),'mean':float(mean)}
                for row,mean in zip(table,means) if row[3]]
        print(json.dumps({'case':name,'status':'PASS','final_groups':rows,
                          'public_output_capacity':capacity,
                          'max_abs_mean_error':float(np.max(np.abs(means-expected_mean)))}),flush=True)
    print(json.dumps({'status':'PASS','cases':len(cases),'spu':version('spu'),
                      'protocol':'ABY3','intermediate_join_reconstructed':False,
                      'only_final_aggregate_outputs':True}),flush=True)


if __name__ == '__main__':
    main()
