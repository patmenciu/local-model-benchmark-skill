"""Offline evidence scoring and historical comparison; never calls a model."""
import argparse
import hashlib
import json
import math
import statistics
import sys
from pathlib import Path

from path_guard import workspace_root, file_path, write_new


def load(root, name):
    raw = file_path(root, name).read_bytes()
    return json.loads(raw, parse_constant=lambda _: (_ for _ in ()).throw(ValueError('non-finite number'))), hashlib.sha256(raw).hexdigest()


def finite(x):
    if isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x) or x < 0:
        raise ValueError('expected nonnegative finite number')
    return float(x)


def score_evidence(evidence, rules, evidence_hash, rules_hash):
    if evidence.get('schema') != 'local-benchmark-evidence-1' or rules.get('schema') != 'local-benchmark-rules-1':
        raise ValueError('unsupported evidence or rules schema')
    if not rules.get('version') or not isinstance(rules.get('tasks'), dict):
        raise ValueError('missing rules version or tasks')
    rows = evidence.get('tasks')
    if not isinstance(rows, list) or not rows:
        raise ValueError('missing evidence tasks')
    ids = [r.get('id') for r in rows if isinstance(r, dict)]
    if len(ids) != len(rows) or any(not isinstance(i, str) or not i for i in ids) or len(set(ids)) != len(ids):
        raise ValueError('invalid or duplicate task id')
    if set(ids) != set(rules['tasks']):
        raise ValueError('task coverage mismatch')
    results = []
    for row in rows:
        rule = rules['tasks'][row['id']]
        if not isinstance(rule, dict) or rule.get('mode') not in ('exact', 'manual'):
            raise ValueError('unsupported scoring rule')
        maximum = finite(rule.get('max_score'))
        if row.get('status') not in ('completed', 'incomplete', 'invalid'):
            raise ValueError('invalid evidence status')
        if row.get('status') != 'completed':
            results.append({'id': row['id'], 'status': 'incomplete', 'score': None})
        elif rule['mode'] == 'manual':
            results.append({'id': row['id'], 'status': 'needs_review', 'score': None})
        else:
            if not isinstance(row.get('answer'), str) or not isinstance(rule.get('expected'), str):
                raise ValueError('exact answers must be strings')
            matched = row['answer'].strip() == rule['expected'].strip()
            results.append({'id': row['id'], 'status': 'scored', 'score': maximum if matched else 0, 'method': 'trimmed_exact'})
    return {'schema': 'local-benchmark-scoring-1', 'evidence_sha256': evidence_hash, 'rules_sha256': rules_hash, 'rules_version': rules['version'], 'tasks': results, 'complete': all(r['status'] == 'scored' for r in results)}


COMPARABLE = ('suite_sha256', 'scoring_version', 'hardware_id', 'contract_id', 'metric_definition', 'data_kind')


def compare(old, new):
    if old.get('schema') != 'local-benchmark-baseline-1' or new.get('schema') != 'local-benchmark-baseline-1':
        raise ValueError('unsupported baseline schema')
    if old.get('status') != 'completed' or new.get('status') != 'completed':
        raise ValueError('baseline comparison requires completed results')
    if not isinstance(old.get('metrics'), dict) or not isinstance(new.get('metrics'), dict):
        raise ValueError('missing metrics')
    if old.get('data_kind') not in ('demo', 'measured') or new.get('data_kind') not in ('demo', 'measured'):
        raise ValueError('invalid data kind')
    checks = {k: ('unknown' if not old.get(k) or not new.get(k) else 'same' if old[k] == new[k] else 'changed') for k in COMPARABLE}
    changes = {}
    for key in ('model_id', 'fingerprint', 'quantization', 'backend_version'):
        changes[key] = 'unknown' if not old.get(key) or not new.get(key) else 'same' if old[key] == new[key] else 'changed'
    metrics = {}
    for key in sorted(set(old.get('metrics', {})) | set(new.get('metrics', {}))):
        a, b = old.get('metrics', {}).get(key), new.get('metrics', {}).get(key)
        if a is None or b is None:
            metrics[key] = {'status': 'unknown'}
        else:
            a, b = finite(a), finite(b)
            metrics[key] = {'status': 'comparable' if all(v == 'same' for v in checks.values()) and all(v != 'unknown' for v in changes.values()) else 'incomparable', 'baseline': a, 'candidate': b, 'delta': b-a, 'percent': (b-a)/a*100 if a else None}
    return {'schema': 'local-benchmark-comparison-1', 'checks': checks, 'changed_configuration': changes, 'metrics': metrics}


def summarize_performance(data):
    if data.get('schema') != 'local-benchmark-performance-1' or not isinstance(data.get('runs'), list):
        raise ValueError('unsupported performance schema')
    identity = data.get('configuration')
    required = ('model_id', 'fingerprint', 'quantization', 'backend_version', 'hardware_id', 'contract_id', 'timing_definition')
    if not isinstance(identity, dict) or any(not isinstance(identity.get(k), str) or not identity[k].strip() for k in required):
        raise ValueError('performance configuration is required')
    seen, values, invalid = set(), {}, []
    keys = ('load_seconds', 'ttft_seconds', 'input_tokens', 'input_seconds', 'output_tokens', 'output_seconds', 'memory_bytes')
    for run in data['runs']:
        rid = run.get('run_id')
        if not isinstance(rid, str) or not rid or rid in seen:
            raise ValueError('invalid or duplicate run id')
        seen.add(rid)
        if run.get('phase') not in ('cold', 'warmup', 'warm') or run.get('status') not in ('completed', 'incomplete', 'invalid'):
            raise ValueError('invalid phase or status')
        if run['status'] != 'completed':
            invalid.append(rid)
            continue
        phase = run['phase']
        for key in keys:
            v = run.get(key)
            if v is not None:
                values.setdefault(phase, {}).setdefault(key, []).append(finite(v))
    summaries = {phase: {k: {'count': len(v), 'median': statistics.median(v), 'min': min(v), 'max': max(v)} for k, v in items.items()} for phase, items in values.items()}
    return {'schema': 'local-benchmark-performance-summary-1', 'configuration': identity, 'phases': summaries, 'invalid_run_ids': invalid, 'note': 'Warmup is reported separately; missing measurements are unknown.'}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    s = p.add_subparsers(dest='action', required=True)
    score = s.add_parser('score'); score.add_argument('evidence'); score.add_argument('rules'); score.add_argument('--output', required=True)
    base = s.add_parser('baseline'); base.add_argument('baseline'); base.add_argument('candidate'); base.add_argument('--output', required=True)
    perf = s.add_parser('performance'); perf.add_argument('input'); perf.add_argument('--output', required=True)
    a = p.parse_args()
    try:
        root = workspace_root(Path.cwd())
        file_path(root, a.output, must_exist=False)
        if a.action == 'score':
            e, eh = load(root, a.evidence); r, rh = load(root, a.rules)
            result = score_evidence(e, r, eh, rh)
        elif a.action == 'baseline':
            old, _ = load(root, a.baseline); new, _ = load(root, a.candidate)
            result = compare(old, new)
        else:
            data, _ = load(root, a.input); result = summarize_performance(data)
        write_new(root, a.output, json.dumps(result, ensure_ascii=False, indent=2) + '\n')
        print('Created result.')
        return 0
    except (ValueError, OSError, TypeError, KeyError, UnicodeError, AttributeError):
        print('Invalid data or inaccessible path.', file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
