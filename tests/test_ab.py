import json
from pathlib import Path
import sys
import tempfile
import unittest
import subprocess

SKILL = Path(__file__).resolve().parents[1] / 'local-model-benchmark'
sys.path.insert(0, str(SKILL / 'scripts'))
from ab import audit


class ABTests(unittest.TestCase):
    def setUp(self):
        self.data = json.loads((SKILL / 'examples' / 'ab-demo.json').read_text())

    def trial(self):
        return audit(self.data)['tasks']['code']

    def test_controlled_five_pairs(self):
        rec = self.trial()
        self.assertEqual(rec['status'], 'controlled')
        self.assertEqual(rec['valid_pairs'], 5)
        self.assertEqual(rec['metrics']['decode_tokens_per_second']['percent_change'], 100)

    def test_configuration_is_not_runtime_evidence(self):
        self.data['runs'][0]['runtime']['kind'] = 'config'
        rec = self.trial()
        self.assertEqual(rec['status'], 'exploratory')
        self.assertIn('off:feature_state_unverified', rec['pairs'][0]['issues'])

    def test_resource_contention_excludes_pair(self):
        self.data['runs'][0]['resource']['competing_workload'] = True
        self.assertEqual(self.trial()['valid_pairs'], 4)

    def test_cold_hit_excludes_pair(self):
        self.data['runs'][0]['cache_hit_tokens'] = 1
        self.assertEqual(self.trial()['valid_pairs'], 4)

    def test_warm_requires_equal_positive_hits(self):
        self.data['contract']['cache_policy'] = 'warm_matched'
        for run in self.data['runs']:
            run['cache_hit_tokens'] = 100
        self.assertEqual(self.trial()['valid_pairs'], 5)
        self.data['runs'][0]['cache_hit_tokens'] = 99
        self.assertEqual(self.trial()['valid_pairs'], 4)

    def test_lopsided_order_is_exploratory(self):
        runs = self.data['runs']
        self.data['runs'] = [r for i in range(0, len(runs), 2)
                             for r in sorted(runs[i:i+2], key=lambda r: r['arm'])]
        self.assertEqual(self.trial()['status'], 'exploratory')

    def test_short_response_has_no_pair_rate(self):
        self.data['runs'][0]['output_tokens'] = 6
        rec = self.trial()
        self.assertEqual(rec['metrics']['decode_tokens_per_second']['n'], 4)
        self.assertIsNone(rec['metrics']['decode_tokens_per_second']['percent_change'])
        self.assertIsNone(rec['metrics']['total_seconds']['percent_change'])

    def test_budget_mismatch_excludes_pair(self):
        self.data['runs'][1]['max_output_tokens'] = 512
        self.assertEqual(self.trial()['valid_pairs'], 4)

    def test_missing_or_unverified_quality_excludes_pair(self):
        self.data['runs'][1]['quality'] = 'unknown'
        self.assertEqual(self.trial()['valid_pairs'], 4)

    def test_mismatched_inputs_exclude_pair(self):
        self.data['runs'][1]['input_id'] = 'other'
        self.assertEqual(self.trial()['valid_pairs'], 4)

    def test_incomplete_pair_is_visible(self):
        self.data['runs'].pop()
        self.assertIn('missing_arm', self.trial()['pairs'][-1]['issues'])

    def test_cli_no_overwrite_or_path_escape(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, 'demo.json').write_text(json.dumps(self.data))
            base = [sys.executable, str(SKILL / 'scripts' / 'ab.py'), 'demo.json', '--output']
            call = lambda name: subprocess.run(base+[name], cwd=tmp, capture_output=True)
            self.assertEqual(call('result.json').returncode, 0)
            self.assertEqual(call('result.json').returncode, 2)
            self.assertEqual(call('../escaped-audit.json').returncode, 2)


if __name__ == '__main__':
    unittest.main()
