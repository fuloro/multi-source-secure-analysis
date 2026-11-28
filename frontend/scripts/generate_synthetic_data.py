"""Generate reproducible synthetic fixtures and exact plaintext oracles (stdlib only)."""
import csv
import json
import random
import re
import sqlite3
from decimal import Decimal, ROUND_HALF_UP, localcontext
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / 'data' / 'synthetic'
SEED = 20261103
SCHEMAS = {
    'medical_insurance': ('insured_members.csv', ['person_id','product_code'],
                          'medical_settlements.csv', ['settlement_id','person_id','total_expense_cent'],
                          ['product_code','record_count','sum_expense_cent','mean_expense_cent'], 1000, 3),
    'consumer_analysis': ('customer_profiles.csv', ['user_id','age_band'],
                         'purchase_records.csv', ['transaction_id','user_id','amount_cent'],
                         ['age_band','transaction_count','sum_amount_cent','mean_amount_cent'], 2000, 4),
}


def dump_csv(path, headers, rows):
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('w',encoding='utf-8',newline='') as f:
        writer=csv.writer(f,lineterminator='\n'); writer.writerow(headers); writer.writerows(rows)


def dump_json(path, value):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')


def validate(left,right,max_group):
    """Fixture validation, not the distributed application's input service."""
    for rows,width in [(left,2),(right,3)]:
        for row in rows:
            if len(row)!=width: return 'COLUMN_COUNT'
            if any(v=='' or v is None for v in row): return 'MISSING_VALUE'
            if any(not re.fullmatch(r'-?\d+',str(v)) for v in row): return 'INTEGER_FORMAT'
    if any(not 1<=int(r[0])<=2147483647 for r in left): return 'ID_RANGE'
    if any(not 1<=int(r[c])<=2147483647 for r in right for c in (0,1)): return 'ID_RANGE'
    if any(not 0<=int(r[2])<=100000000 for r in right): return 'AMOUNT_RANGE'
    if any(not 1<=int(r[1])<=max_group for r in left): return 'GROUP_CODE'
    if len({r[0] for r in left})!=len(left): return 'DUPLICATE_LEFT_ID'
    if len({r[0] for r in right})!=len(right): return 'DUPLICATE_RECORD_ID'
    if len(left)>4 or len(right)>4: return 'CAPACITY_EXCEEDED'
    return None


def oracle(left,right):
    groups={}; joined=[]
    for person,group in left:
        for record,other,amount in right:
            if person==other:
                joined.append([person,group,record,amount])
                count,total=groups.get(group,(0,0));groups[group]=(count+1,total+amount)
    exact=[]; rows=[]
    for group,(count,total) in sorted(groups.items()):
        value=Fraction(total,count)
        with localcontext() as ctx:
            ctx.prec=40
            mean=Decimal(total)/Decimal(count)
            display=(mean/100).quantize(Decimal('0.01'),rounding=ROUND_HALF_UP)
            rows.append([group,count,total,format(mean.quantize(Decimal('0.000000000001')),'f')])
        exact.append({'group':group,'count':count,'sum_cent':total,
                      'mean_cent_numerator':value.numerator,'mean_cent_denominator':value.denominator,
                      'mean_yuan_display':str(display)})
    return sorted(joined),rows,exact


def sqlite_check(left,right,expected):
    """Independent SQL oracle checks Join multiplicity and aggregation."""
    with sqlite3.connect(':memory:') as db:
        db.executescript('CREATE TABLE a(id INTEGER,g INTEGER); CREATE TABLE b(rid INTEGER,id INTEGER,v INTEGER);')
        db.executemany('INSERT INTO a VALUES (?,?)',left)
        db.executemany('INSERT INTO b VALUES (?,?,?)',right)
        actual=db.execute('SELECT a.g, COUNT(*), SUM(b.v), AVG(b.v) FROM a INNER JOIN b ON a.id=b.id GROUP BY a.g ORDER BY a.g').fetchall()
        assert len(actual)==len(expected)
        for got,want in zip(actual,expected):
            assert got[:3]==(want['group'],want['count'],want['sum_cent'])
            assert abs(got[3]-float(Fraction(want['mean_cent_numerator'],want['mean_cent_denominator'])))<1e-9


def fixtures(base,main):
    demo_amounts=[1200,800,3000,9000] if main else [299,0,1999,8888]
    left=[[base+1,1],[base+2,2],[base+3,1],[base+4,3 if main else 4]]
    right=[[base+101,base+1,demo_amounts[0]],[base+102,base+1,demo_amounts[1]],
           [base+103,base+2,demo_amounts[2]],[base+104,base+99,demo_amounts[3]]]
    cases=[('demo',left,right,None),
           ('repeated_amount',[[base+1,1]],[[base+101,base+1,250],[base+102,base+1,250]],None),
           ('fractional_mean',[[base+1,1]],[[base+101,base+1,1],[base+102,base+1,2],[base+103,base+1,5]],None),
           ('no_overlap',[[base+1,1]],[[base+101,base+99,900]],None),
           ('empty_left',[],[[base+101,base+1,900]],None),
           ('empty_right',[[base+1,1]],[],None),
           ('zero_amount',[[base+1,1]],[[base+101,base+1,0]],None)]
    cases += [('reject_duplicate_subject',[[base+1,1],[base+1,2]],right,'DUPLICATE_LEFT_ID'),
              ('reject_duplicate_record',left,[right[0],right[0]],'DUPLICATE_RECORD_ID'),
              ('reject_missing_amount',left,[[base+101,base+1,'']],'MISSING_VALUE'),
              ('reject_negative_amount',left,[[base+101,base+1,-1]],'AMOUNT_RANGE'),
              ('reject_unknown_group',[[base+1,99]],right,'GROUP_CODE'),
              ('reject_capacity',left+[[base+5,1]],right,'CAPACITY_EXCEEDED'),
              ('reject_scientific_amount',left,[[base+101,base+1,'1e3']],'INTEGER_FORMAT'),
              ('reject_amount_limit',left,[[base+101,base+1,100000001]],'AMOUNT_RANGE')]
    return cases


def main():
    index=[]
    rng=random.Random(SEED)
    for scenario,(lf,lh,rf,rh,oh,base,max_group) in SCHEMAS.items():
        for name,left,right,error in fixtures(base,scenario=='medical_insurance'):
            # Deterministic row order variation; source values themselves are hand designed.
            left=[r[:] for r in left];right=[r[:] for r in right]
            rng.shuffle(left);rng.shuffle(right)
            folder=ROOT/scenario/name
            dump_csv(folder/'owner_a'/lf,lh,left)
            dump_csv(folder/'owner_b'/rf,rh,right)
            config={'scenario':scenario,'period_start':'2026-10-01','period_end_exclusive':'2026-11-01',
                    'currency':'CNY','amount_unit':'cent','left_capacity':4,'right_capacity':4}
            dump_json(folder/'public_config.json',config)
            assert validate(left,right,max_group)==error,(scenario,name)
            expected={'expected_status':'REJECT' if error else 'SUCCESS','error_code':error,
                      'synthetic_only':True,'source_seed':SEED}
            if error is None:
                joined,rows,exact=oracle(left,right)
                sqlite_check(left,right,exact)
                dump_csv(folder/'reference_only'/'expected_join.csv',['subject_id','group_code','record_id','amount_cent'],joined)
                dump_csv(folder/'reference_only'/'expected_result.csv',oh,rows)
                expected.update(actual_left_rows=len(left),actual_right_rows=len(right),
                                matching_records=len(joined),groups=exact)
            dump_json(folder/'reference_only'/'expected.json',expected)
            # Read the saved CSV back and validate the serialized representations too.
            with (folder/'owner_a'/lf).open(encoding='utf-8',newline='') as f:
                reader=csv.reader(f); assert next(reader)==lh; read_left=list(reader)
            with (folder/'owner_b'/rf).open(encoding='utf-8',newline='') as f:
                reader=csv.reader(f); assert next(reader)==rh; read_right=list(reader)
            assert validate(read_left,read_right,max_group)==error
            if error is None:
                parsed_left=[list(map(int,r)) for r in read_left]
                parsed_right=[list(map(int,r)) for r in read_right]
                assert oracle(parsed_left,parsed_right)[2]==expected['groups']
            index.append({'scenario':scenario,'case':name,'status':expected['expected_status'],
                          'error_code':error,'folder':f'{scenario}/{name}'})
    dump_json(ROOT/'reference_only'/'case_index.json',{'seed':SEED,'cases':index})
    print(json.dumps({'status':'PASS','scenarios':2,'cases':len(index),
                      'valid_cases':sum(c['status']=='SUCCESS' for c in index),
                      'invalid_cases':sum(c['status']=='REJECT' for c in index),
                      'checks':'CSV roundtrip, fixture constraints, exact Fraction/Decimal oracle, independent SQLite Join/aggregation'},ensure_ascii=False))


if __name__=='__main__':
    main()
