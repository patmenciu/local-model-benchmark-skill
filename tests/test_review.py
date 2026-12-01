import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'local-model-benchmark' / 'scripts'
sys.path.insert(0, str(SCRIPTS))
import review


class ReviewTests(unittest.TestCase):
    def test_score_changes_without_changing_evidence_and_preserves_manual(self):
        evidence = {'schema': 'local-benchmark-evidence-1', 'tasks': [{'id': '中', 'status': 'completed', 'answer': '通过'}, {'id': 'en', 'status': 'completed', 'answer': 'yes'}]}
        rules = {'schema': 'local-benchmark-rules-1', 'version': 'one', 'tasks': {'中': {'mode': 'exact', 'max_score': 1, 'expected': '通过'}, 'en': {'mode': 'manual', 'max_score': 1}}}
        before = copy.deepcopy(evidence)
        result = review.score_evidence(evidence, rules, 'e', 'r')
        self.assertEqual(result['tasks'][0]['score'], 1)
        self.assertEqual(result['tasks'][1]['status'], 'needs_review')
        rules['tasks']['中']['expected'] = '否'
        self.assertEqual(review.score_evidence(evidence, rules, 'e', 'new')['tasks'][0]['score'], 0)
        self.assertEqual(evidence, before)

    def test_duplicate_or_missing_coverage_rejected(self):
        e = {'schema': 'local-benchmark-evidence-1', 'tasks': [{'id': 'x', 'status':'completed'}, {'id': 'x', 'status':'completed'}]}
        r = {'schema': 'local-benchmark-rules-1', 'version': 'v', 'tasks': {'x': {'mode': 'manual', 'max_score': 1}}}
        with self.assertRaises(ValueError): review.score_evidence(e, r, 'e', 'r')
        e['tasks'].pop(); e['tasks'][0]['id'] = 'other'
        with self.assertRaises(ValueError): review.score_evidence(e, r, 'e', 'r')

    def test_performance_separates_phases_and_invalid(self):
        data = {'schema': 'local-benchmark-performance-1', 'configuration': {k:'demo' for k in ('model_id','fingerprint','quantization','backend_version','hardware_id','contract_id','timing_definition')}, 'runs': [{'run_id':'c','phase':'cold','status':'completed','ttft_seconds':10}, {'run_id':'a','phase':'warm','status':'completed','ttft_seconds':1}, {'run_id':'b','phase':'warm','status':'completed','ttft_seconds':3}, {'run_id':'bad','phase':'warm','status':'invalid','ttft_seconds':100}]}
        result = review.summarize_performance(data)
        self.assertEqual(result['phases']['warm']['ttft_seconds']['median'], 2)
        self.assertEqual(result['invalid_run_ids'], ['bad'])
        data['runs'][1]['ttft_seconds'] = True
        with self.assertRaises(ValueError): review.summarize_performance(data)

    def test_baseline_conditions_and_zero(self):
        path = ROOT / 'local-model-benchmark' / 'examples' / 'baseline-demo.json'
        a = json.loads(path.read_text()); b = copy.deepcopy(a)
        a['metrics']['model_seconds'] = 0
        result = review.compare(a, b)
        self.assertEqual(result['metrics']['model_seconds']['status'], 'comparable')
        self.assertIsNone(result['metrics']['model_seconds']['percent'])
        b['suite_sha256'] = 'different'
        self.assertEqual(review.compare(a,b)['metrics']['score']['status'], 'incomparable')
        b['status'] = 'incomplete'
        with self.assertRaises(ValueError): review.compare(a,b)

    def test_cli_output_is_new_and_escape_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            demo = (ROOT / 'local-model-benchmark' / 'examples' / 'performance-demo.json').read_text()
            (root / 'in.json').write_text(demo)
            cmd = [sys.executable, str(SCRIPTS / 'review.py'), 'performance', 'in.json', '--output', 'out.json']
            self.assertEqual(subprocess.run(cmd, cwd=root, capture_output=True).returncode, 0)
            original = (root / 'out.json').read_bytes()
            self.assertEqual(subprocess.run(cmd, cwd=root, capture_output=True).returncode, 2)
            self.assertEqual((root / 'out.json').read_bytes(), original)
            cmd[-1] = '../outside.json'
            self.assertEqual(subprocess.run(cmd, cwd=root, capture_output=True).returncode, 2)


if __name__ == '__main__': unittest.main()
