"""Run all 30 submitted fixtures through C's public application + extra MPC cases."""
from datetime import datetime, timezone
import argparse
import hashlib
import json
from pathlib import Path
import platform
import subprocess
import tempfile
import traceback

from .model import AppError, SCHEMAS, compare_rows, make_row
from .service import run_application

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / 'backend/groupby/test'


def fixture_config(scenario, case='demo', mode='mpc_simulator'):
    folder = FIXTURES / scenario / case
    left, right, *_ = SCHEMAS[scenario]
    return dict(scenario=scenario, mode=mode, synthetic_only=True,
                left_path=str(folder / 'owner_a' / left), right_path=str(folder / 'owner_b' / right),
                left_capacity=4, right_capacity=4, recipient='analyst', compare_reference=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--mode', choices=['mpc_simulator', 'reference'], default='mpc_simulator')
    args = parser.parse_args()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    records, integrity = [], []
    for scenario in SCHEMAS:
        base = FIXTURES / scenario
        manifest = json.loads((base / 'SHA256SUMS.json').read_text(encoding='utf-8-sig'))
        mismatches = [name for name, digest in manifest.items()
                      if hashlib.sha256((base / name).read_bytes()).hexdigest() != digest]
        integrity.append({'scenario': scenario, 'passed': not mismatches, 'mismatches': mismatches})
        index = json.loads((base / 'reference_only/case_index.json').read_text(encoding='utf-8-sig'))
        for item in index['cases']:
            cfg = fixture_config(scenario, item['case'], args.mode)
            expected = json.loads((base / item['case'] / 'reference_only/expected.json').read_text(encoding='utf-8-sig'))
            record = {'scenario': scenario, 'case': item['case'], 'mpc_executed': False}
            try:
                try:
                    result = run_application(cfg)
                except AppError as exc:
                    if expected['expected_status'] != 'REJECT' or exc.code != expected['error_code']:
                        raise
                    record.update(passed=True, rejected=True, error_code=exc.code)
                else:
                    if expected['expected_status'] != 'SUCCESS':
                        raise AssertionError('Invalid input was accepted')
                    wanted = [make_row(row['group'], row['count'], row['sum_cent']) for row in expected['groups']]
                    compare_rows(result['rows'], wanted)
                    record.update(passed=True, rejected=False, **{'result': result, 'mpc_executed': result['mpc_executed']})
            except Exception:
                record.update(passed=False, failure=traceback.format_exc())
            records.append(record)
            print(scenario, item['case'], 'PASS' if record['passed'] else 'FAIL', flush=True)

    # The submitted business fixtures reject duplicate left IDs. Explicitly test
    # the kernel's many-to-many capability under a separate opt-in contract.
    for label, left, right, expected in [
        ('duplicate_left_2x3', 'person_id,product_code\n1,1\n1,1\n',
         'settlement_id,person_id,total_expense_cent\n1,1,100\n2,1,200\n3,1,300\n', [make_row(1, 6, 1200)]),
        ('max_int_id_zero_amount', 'person_id,product_code\n2147483647,1\n',
         'settlement_id,person_id,total_expense_cent\n1,2147483647,0\n', [make_row(1, 1, 0)]),
    ]:
        record = {'scenario': 'medical_insurance', 'case': label, 'mpc_executed': False}
        try:
            with tempfile.TemporaryDirectory(prefix='member-c-', dir=args.output.resolve().parent) as folder:
                folder = Path(folder)
                (folder / 'left.csv').write_text(left, encoding='utf-8')
                (folder / 'right.csv').write_text(right, encoding='utf-8')
                cfg = fixture_config('medical_insurance', mode=args.mode)
                cfg.update(left_path=str(folder / 'left.csv'), right_path=str(folder / 'right.csv'),
                           allow_duplicate_left_ids=True)
                result = run_application(cfg)
                compare_rows(result['rows'], expected)
                record.update(passed=True, rejected=False, result=result, mpc_executed=result['mpc_executed'])
        except Exception:
            record.update(passed=False, failure=traceback.format_exc())
        records.append(record)
        print(label, 'PASS' if record['passed'] else 'FAIL', flush=True)
    try:
        revision = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
    except (OSError, subprocess.CalledProcessError):
        revision = 'source archive; see source_sha256 in results'
    report = {'mode': args.mode, 'synthetic_only': True, 'production_ready': False,
              'generated_at': datetime.now(timezone.utc).isoformat(), 'base_revision': revision,
              'host_platform': platform.platform(), 'integrity': integrity, 'cases': records,
              'summary': {'total': len(records), 'passed': sum(r['passed'] for r in records),
                          'mpc_executed': sum(r['mpc_executed'] for r in records),
                          'rejected': sum(r.get('rejected', False) for r in records)}}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(report['summary']), flush=True)
    return 0 if all(r['passed'] for r in records) and all(r['passed'] for r in integrity) else 1


if __name__ == '__main__':
    raise SystemExit(main())
