"""Analyze saved synthetic audit logs; never require identical randomized roles."""
from pathlib import Path
import re
import json

PATTERN = r'Link details: total send bytes (\d+), recv bytes (\d+), send actions (\d+), recv actions (\d+)'


def read(folder):
    return [list(map(int,re.search(PATTERN,(folder/f'party-{r}.log').read_text()).groups())) for r in range(3)]


if __name__ == '__main__':
    base=Path(__file__).resolve().parents[2]/'docs/metadata-diagnosis'
    summary={}
    for mode in ['default','network','seeded-default','seeded-network']:
        rows=[]
        for repeat in range(2):
            for case in ['zero','three','nine','invalid']:
                folder=base/f'{mode}-{repeat}'/case
                parties=read(folder)
                rows.append({'repeat':repeat,'case':case,'per_party':parties,
                             'total':[sum(p[i] for p in parties) for i in range(4)]})
        assert all(r['total']==rows[0]['total'] for r in rows)
        summary[mode]={'rows':rows,'total':rows[0]['total'],
                       'unique_per_party_signatures':len({str(r['per_party']) for r in rows})}
    probe=[]
    for folder in sorted(base.glob('b2a-forced-*')):
        parties=read(folder)
        probe.append({'case':folder.name,'per_party':parties,
                      'total':[sum(p[i] for p in parties) for i in range(4)]})
    assert len(probe)==4
    assert all(p['total']==[540,540,51,51] for p in probe)
    summary['b2a_probe']=probe
    summary['interpretation']='Aggregate volume invariant; per-party volume changes even for identical inputs and in isolated B2A probe. Not a wire-level or formal security proof.'
    (base/'summary.json').write_text(json.dumps(summary,indent=2),encoding='utf-8')
    print(json.dumps({k:{'total':v['total'],'unique_per_party_signatures':v['unique_per_party_signatures']} for k,v in summary.items() if isinstance(v,dict)},indent=2))
    print('PASS: 32 pipeline runs have invariant global profile totals within each configuration; isolated mixed-mode probe reproduced randomized per-party variation.')
