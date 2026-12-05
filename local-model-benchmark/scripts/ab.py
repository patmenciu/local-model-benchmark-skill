"""Offline audit of paired acceleration measurements. Never runs a model."""
import argparse
import json
import statistics
import sys
from collections import defaultdict

from path_guard import workspace_root, write_new
from review import finite, load

KINDS = ('writing', 'code', 'long_recall', 'long_analysis')
METRICS = ('ttft_seconds', 'prefill_seconds', 'decode_seconds', 'total_seconds',
           'input_tokens', 'output_tokens', 'prefill_tokens_per_second',
           'decode_tokens_per_second', 'memory_bytes', 'swap_delta_bytes',
           'acceptance_pct')


def known(value):
    return isinstance(value, str) and bool(value.strip()) and value.lower().strip() != 'unknown'


def count(value):
    if type(value) is not int or value < 0:
        raise ValueError('expected nonnegative integer')
    return value


def audit(data):
    if data.get('schema') != 'local-benchmark-ab-1' or data.get('data_kind') not in ('demo', 'measured'):
        raise ValueError('unsupported A/B schema')
    contract = data['contract']
    fields = ('feature', 'engine_version', 'model_fingerprint', 'quantization', 'hardware_id',
              'timing_definition', 'thinking_mode', 'cache_policy')
    if not all(known(contract.get(k)) for k in fields):
        raise ValueError('missing controlled identity')
    if contract['cache_policy'] not in ('cold_no_hit', 'warm_matched'):
        raise ValueError('unsupported cache policy')
    for key in ('max_output_tokens', 'context_tokens'):
        if not count(contract[key]):
            raise ValueError('empty token budget')
    if contract['max_output_tokens'] > contract['context_tokens']:
        raise ValueError('output exceeds context')
    if contract['thinking_mode'] != 'off' and not count(contract['thinking_budget_tokens']):
        raise ValueError('missing thinking budget')
    if contract['thinking_mode'] == 'off' and count(contract.get('thinking_budget_tokens', 0)):
        raise ValueError('nonzero thinking budget with thinking off')
    finite(contract['temperature'])
    min_output = count(data.get('min_decode_tokens', 32))
    min_pairs = count(data.get('min_pairs', 5))
    if min_pairs < 2 or min_output < 2:
        raise ValueError('weak comparison threshold')
    runs = data['runs']
    if not isinstance(runs, list) or not runs:
        raise ValueError('no runs')
    ids, pairs = set(), defaultdict(dict)
    for index, run in enumerate(runs):
        rid, task, pair, arm = (run[k] for k in ('run_id', 'task', 'pair', 'arm'))
        if not known(rid) or rid in ids or not known(pair) or task not in KINDS or arm not in ('off', 'on'):
            raise ValueError('invalid run identifier')
        ids.add(rid)
        if arm in pairs[(task, pair)]:
            raise ValueError('duplicate arm')
        pairs[task, pair][arm] = index, run

    results, orders = defaultdict(list), defaultdict(list)
    for (task, pair), arms in pairs.items():
        issues = []
        if len(arms) != 2:
            issues.append('missing_arm')
        pure = {}
        for arm, (index, run) in arms.items():
            if run.get('status') != 'completed' or run.get('quality') != 'pass':
                issues.append(arm + ':incomplete_or_quality_unverified')
            proof = run.get('runtime', {})
            if (proof.get('state') != arm or proof.get('kind') not in ('runtime_log', 'engine_telemetry')
                    or not known(proof.get('evidence_id'))):
                issues.append(arm + ':feature_state_unverified')
            res = run.get('resource', {})
            if (res.get('preflight') != 'pass' or res.get('competing_workload') is not False
                    or any(res.get(k) is None for k in ('free_memory_bytes', 'gpu_util_pct', 'swap_bytes'))):
                issues.append(arm + ':resource_preflight_not_clear')
            for key in ('free_memory_bytes', 'gpu_util_pct', 'swap_bytes'):
                if res.get(key) is not None:
                    val = finite(res[key])
                    if key == 'gpu_util_pct' and val > 100:
                        raise ValueError('invalid GPU utilization')
            if run.get('thinking_mode') != contract['thinking_mode'] or run.get('max_output_tokens') != contract['max_output_tokens']:
                issues.append(arm + ':reasoning_or_output_budget_mismatch')
            if run.get('thinking_budget_tokens', 0) != contract.get('thinking_budget_tokens', 0):
                issues.append(arm + ':thinking_budget_mismatch')
            if run.get('status') not in ('completed', 'incomplete', 'invalid'):
                raise ValueError('invalid run status')
            cache = run.get('cache_hit_tokens')
            if cache is None or (contract['cache_policy'] == 'cold_no_hit' and cache != 0):
                issues.append(arm + ':cache_not_controlled')
            if cache is not None:
                count(cache)
            vals = {}
            for key in METRICS:
                raw = run.get(key)
                if raw is not None:
                    if key == 'swap_delta_bytes':
                        vals[key] = float(raw) if type(raw) is int else None
                        if vals[key] is None:
                            raise ValueError('invalid swap delta')
                    elif key in ('input_tokens', 'output_tokens'):
                        vals[key] = count(raw)
                    else:
                        vals[key] = finite(raw)
            for kind, metric in (('prefill', 'input_tokens'), ('decode', 'output_tokens')):
                # Derive rates from explicit phase times and actual token counts only.
                vals.pop(kind + '_tokens_per_second', None)
                seconds = vals.get(kind + '_seconds')
                if seconds and metric in vals and (kind != 'decode' or vals[metric] >= min_output):
                    vals[kind + '_tokens_per_second'] = vals[metric] / seconds
            if vals.get('acceptance_pct', 0) > 100:
                raise ValueError('invalid acceptance percentage')
            if cache is not None and vals.get('input_tokens') is not None and cache > vals['input_tokens']:
                raise ValueError('cache hit exceeds input')
            pure[arm] = vals
        if len(arms) == 2:
            off, on = arms['off'][1], arms['on'][1]
            if not known(off.get('input_id')) or off.get('input_id') != on.get('input_id'):
                issues.append('input_mismatch_or_unverified')
            if (pure['off'].get('input_tokens') is not None and pure['on'].get('input_tokens') is not None
                    and pure['off']['input_tokens'] != pure['on']['input_tokens']):
                issues.append('input_token_count_mismatch')
            if contract['cache_policy'] == 'warm_matched' and (not off.get('cache_hit_tokens')
                    or off.get('cache_hit_tokens') != on.get('cache_hit_tokens')):
                issues.append('warm_cache_not_matched')
        if not issues and abs(arms['off'][0] - arms['on'][0]) != 1:
            issues.append('pair_not_adjacent')
        if not issues:
            orders[task].append((min(x[0] for x in arms.values()),
                                 'off_first' if arms['off'][0] < arms['on'][0] else 'on_first'))
        results[task].append({'pair': pair, 'status': 'excluded' if issues else 'included',
                              'issues': issues, 'metrics': {} if issues else pure})

    summaries = {}
    for task, rows in results.items():
        good = [r['metrics'] for r in rows if r['status'] == 'included']
        order = [v for _, v in sorted(orders[task])]
        balanced = bool(order) and abs(order.count('on_first') - order.count('off_first')) <= 1
        comparable = balanced and len(good) >= min_pairs
        metrics = {}
        for key in METRICS:
            if key == 'acceptance_pct':
                samples = [r['on'][key] for r in good if key in r['on']]
                if samples:
                    metrics[key] = {'n': len(samples), 'on_median': statistics.median(samples)}
                continue
            samples = [(r['off'][key], r['on'][key]) for r in good
                       if key in r['off'] and key in r['on']]
            if not samples:
                continue
            off, on = (statistics.median(v) for v in zip(*samples))
            same_length = all(r['off'].get('output_tokens') is not None
                              and r['off'].get('output_tokens') == r['on'].get('output_tokens') for r in good)
            delta_ok = (comparable and len(samples) >= min_pairs
                        and (key not in ('total_seconds', 'decode_seconds') or same_length))
            metrics[key] = {'n': len(samples), 'off_median': off, 'on_median': on,
                            'off_min': min(a for a, _ in samples), 'off_max': max(a for a, _ in samples),
                            'on_min': min(b for _, b in samples), 'on_max': max(b for _, b in samples),
                            'percent_change': (on-off)/off*100 if delta_ok and off > 0 else None}
        summaries[task] = {'valid_pairs': len(good), 'order': order, 'counterbalanced': balanced,
                           'status': 'controlled' if comparable else 'exploratory',
                           'metrics': metrics, 'pairs': rows}
    return {'schema': 'local-benchmark-ab-audit-1', 'data_kind': data['data_kind'],
            'tasks': summaries,
            'note': 'Self-reported evidence; descriptive medians, not significance or an overall speedup. Missing metrics are unknown.'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input')
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    try:
        root = workspace_root('.')
        data, digest = load(root, args.input)
        result = audit(data)
        result['input_sha256'] = digest
        write_new(root, args.output, json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + '\n')
    except (ValueError, TypeError, KeyError, AttributeError, OSError, OverflowError, UnicodeError):
        print('Invalid data or inaccessible path.', file=sys.stderr)
        return 2
    print('Created A/B audit.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
