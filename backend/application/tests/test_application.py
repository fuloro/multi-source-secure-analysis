"""Standard-library tests: validation, oracle and local UI job lifecycle."""
import copy
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from backend.application.model import AppError, validate_config, load_inputs, reference_rows, compare_rows
from backend.application.service import JobService, run_application
from backend.application.verify import fixture_config, FIXTURES


class ApplicationTests(unittest.TestCase):
    def test_all_thirty_fixture_inputs_and_expected_results(self):
        for scenario in ('medical_insurance', 'consumer_analysis'):
            index = json.loads((FIXTURES / scenario / 'reference_only/case_index.json').read_text())
            for item in index['cases']:
                with self.subTest(scenario=scenario, case=item['case']):
                    cfg = validate_config(fixture_config(scenario, item['case'], 'reference'))
                    if item['status'] == 'REJECT':
                        with self.assertRaises(AppError) as caught:
                            load_inputs(cfg)
                        self.assertEqual(caught.exception.code, item['error_code'])
                    else:
                        result = run_application(cfg)
                        expected = json.loads((FIXTURES / scenario / item['case'] / 'reference_only/expected.json').read_text())
                        self.assertEqual([(r['group_code'], r['count'], r['sum_cent']) for r in result['rows']],
                                         [(r['group'], r['count'], r['sum_cent']) for r in expected['groups']])
                        self.assertFalse(result['mpc_executed'])
                        self.assertFalse(result['comparison']['independent_mpc_comparison'])

    def test_invalid_configuration_is_rejected(self):
        base = fixture_config('medical_insurance', mode='reference')
        for change, code in [({'synthetic_only': False}, 'SYNTHETIC_ONLY'),
                             ({'left_capacity': True}, 'CONFIG_RANGE'),
                             ({'left_capacity': 0}, 'CONFIG_RANGE'),
                             ({'left_capacity': 100}, 'CAPACITY_LIMIT'),
                             ({'max_amount_cent': 2147483647}, 'SUM_OVERFLOW_BOUND'),
                             ({'mode': 'secure'}, 'MODE'), ({'unexpected': 1}, 'CONFIG_SCHEMA'),
                             ({'aggregates': ['median']}, 'AGGREGATES'),
                             ({'protocol': 'SEMI2K'}, 'UNSUPPORTED_RUNTIME')]:
            with self.subTest(change=change), self.assertRaises(AppError) as caught:
                validate_config(dict(base, **change))
            self.assertEqual(caught.exception.code, code)

    def test_csv_integer_normalization_and_duplicate_detection(self):
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / 'left.csv'
            cfg = validate_config(fixture_config('medical_insurance', mode='reference'))
            cfg['left_path'] = str(file)
            for body, code in [('person_id,product_code\n01,1\n1,2\n', 'DUPLICATE_LEFT_ID'),
                               ('person_id,product_code\n2147483648,1\n', 'ID_RANGE'),
                               ('person_id,product_code\n 1,1\n', 'INTEGER_FORMAT'),
                               ('person_id,person_id\n1,1\n', 'CSV_SCHEMA'),
                               ('person_id,product_code\n1,\n', 'MISSING_VALUE')]:
                file.write_text(body)
                with self.subTest(body=body), self.assertRaises(AppError) as caught:
                    load_inputs(cfg)
                self.assertEqual(caught.exception.code, code)

    def test_many_to_many_oracle_and_permutation_alignment(self):
        cfg = validate_config(fixture_config('medical_insurance', mode='reference'))
        left = [{'person_id': 1, 'product_code': 1}] * 2
        right = [{'person_id': 1, 'total_expense_cent': n} for n in (100, 200, 300)]
        rows = reference_rows(left, right, cfg)
        self.assertEqual((rows[0]['count'], rows[0]['sum_cent']), (6, 1200))
        compare_rows(rows, list(reversed(rows)))
        broken = copy.deepcopy(rows)
        broken[0]['count'] = 5
        with self.assertRaises(AppError):
            compare_rows(broken, rows)

    def test_job_success_access_guard_and_isolated_result(self):
        service = JobService()
        try:
            cfg = fixture_config('medical_insurance', mode='reference')
            with self.assertRaises(AppError):
                service.submit(cfg, 'other')
            job = service.submit(cfg, 'analyst')
            service.close()  # join the real worker; do not assume filesystem speed
            self.assertEqual(service.get_status(job, 'analyst')['status'], 'SUCCEEDED')
            with self.assertRaises(AppError):
                service.get_result(job, 'other')
            result = service.get_result(job, 'analyst')
            result['rows'].clear()
            self.assertTrue(service.get_result(job, 'analyst')['rows'])
        finally:
            service.close()

    def test_job_failure_no_traceback_or_input_in_ui(self):
        service = JobService()
        try:
            with patch('backend.application.service.run_application', side_effect=RuntimeError('private input sentinel')):
                job = service.submit(fixture_config('medical_insurance', mode='reference'), 'analyst')
                service.close()
            state = service.get_status(job, 'analyst')
            self.assertEqual(state['status'], 'FAILED')
            self.assertNotIn('sentinel', json.dumps(state))
            with self.assertRaises(AppError):
                service.get_result(job, 'analyst')
        finally:
            service.close()


if __name__ == '__main__':
    unittest.main()
