"""Same public shapes, different private matching cardinalities. Synthetic audit."""
import json
from pathlib import Path
from verify_join import execute
from verify_join_groupby import pipeline, reference


def main(output_name='validation-metadata', audit_options=None):
    import numpy as np
    base = Path(__file__).resolve().parents[2] / 'docs' / output_name
    cases = [
        ('zero', [[1,10],[2,20],[3,10]], [[4,1],[5,2],[6,5]], [1,1,1], [1,1,1]),
        ('three', [[1,10],[2,20],[3,10]], [[1,1],[2,2],[3,5]], [1,1,1], [1,1,1]),
        ('nine', [[1,10],[1,20],[1,10]], [[1,1],[1,2],[1,5]], [1,1,1], [1,1,1]),
        ('invalid', [[1,10],[1,20],[1,10]], [[1,1],[1,2],[1,5]], [0,0,0], [1,1,1]),
    ]
    records = []
    for name,left,right,lv,rv in cases:
        print('RUN '+name, flush=True)
        folder = base / name
        folder.mkdir(parents=True, exist_ok=True)
        args = (np.asarray(left,dtype=np.int32),np.asarray(right,dtype=np.int32),
                np.asarray(lv,dtype=np.bool_),np.asarray(rv,dtype=np.bool_))
        (table,mean),audit = execute(args,kernel=pipeline,audit_dir=str(folder),audit_options=audit_options)
        expected = reference(left,right,lv,rv)
        expected_table=np.zeros((9,4),dtype=np.int32)
        expected_mean=np.zeros(9,dtype=np.float32)
        for i,(key,count,total,avg) in enumerate(expected):
            expected_table[i]=[key,count,total,1]
            expected_mean[i]=avg
        np.testing.assert_array_equal(table,expected_table)
        np.testing.assert_allclose(mean,expected_mean,atol=1e-3,rtol=1e-3)
        audit.update(case=name,synthetic_actual_matches=sum(row[1] for row in expected),
                     join_capacity=9,group_membership_shape=[9,9],
                     final_shapes=[list(table.shape),list(mean.shape)])
        records.append(audit)
        print(json.dumps(audit),flush=True)
    signatures=[(r['executable_sha256'],r['join_capacity'],r['group_membership_shape'],
                 r['final_shapes'],[(p['input_share_bytes'],p['output_share_bytes']) for p in r['parties']]) for r in records]
    assert all(sig==signatures[0] for sig in signatures)
    (base/'measurements.json').write_text(json.dumps(records,indent=2),encoding='utf-8')
    print('PASS: fixed executable, capacities, secret share payload sizes, and correct aggregates',flush=True)


if __name__ == '__main__':
    main()
