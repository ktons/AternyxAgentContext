"""Compare matched rounds of pre-aggregated benchmark CSV files. Read only."""
import argparse
import csv
import json
import math
import statistics as stats
import sys
from collections import Counter, defaultdict


def rows(path, names):
    if len(set(names)) != len(names) or not all(names):
        raise ValueError(f'{path}: column mapping must be distinct and nonempty')
    with open(path, encoding='utf-8-sig', newline='') as f:
        reader = csv.reader(f, strict=True)
        header = [s.strip() for s in next(reader, [])]
        if len(set(header)) != len(header) or not all(header):
            raise ValueError(f'{path}: duplicate or blank column')
        missing = set(names) - set(header)
        if missing:
            raise ValueError(f'{path}: missing columns {sorted(missing)}')
        indexes = [header.index(n) for n in names]
        for row in reader:
            if not row:
                continue
            where = f'{path}:{reader.line_num}'
            if len(row) != len(header):
                raise ValueError(f'{where}: wrong field count')
            yield where, [row[i].strip() for i in indexes]


def number(text, where, clock=False):
    if clock and text.upper() in ('', 'NA', 'N/A', 'UNKNOWN', '[N/A]'):
        return None
    try:
        value = float(text)
    except ValueError:
        raise ValueError(f'{where}: invalid number {text!r}') from None
    if not math.isfinite(value) or value < 0 or (clock and value == 0):
        raise ValueError(f'{where}: invalid value {text!r}')
    return value


def check_key(table, key, where):
    if not all(key) or key in table:
        raise ValueError(f'{where}: empty or duplicate key {key}')


def load_clocks(a):
    clocks = {}
    if not a.clocks:
        return clocks
    names = [a.clock_case, *(a.clock_keys or [a.run]), *a.state_cols]
    for where, fields in rows(a.clocks, names):
        scene, *ids, state, gpu, mem = fields
        if a.clock_keys:
            rnd, variant = ids
        else:
            rnd, _, variant = ids[0].partition('-')
        key = scene, rnd, variant
        check_key(clocks, key, where)
        state = state.upper()
        clocks[key] = dict(pstate=None if state in ('', 'NA', 'N/A', 'UNKNOWN', '[N/A]') else state,
                           graphics=number(gpu, where, True), memory=number(mem, where, True))
    return clocks


def compare_clocks(left, right, tolerance):
    missing, different = [], []
    for field in ('pstate', 'graphics', 'memory'):
        x, y = left.get(field), right.get(field)
        if x is None or y is None:
            missing.append(field)
        elif (x != y if field == 'pstate' else abs(y - x) / x > tolerance):
            different.append(field)
    status = 'missing' if missing else 'mismatch' if different else 'within_tolerance'
    return dict(status=status, missing=missing, mismatch=different, baseline=left, candidate=right)


def summarize(values):
    center = stats.median(values)
    return dict(median=center, min=min(values), max=max(values),
                mad=stats.median(abs(x - center) for x in values), pstdev=stats.pstdev(values))


def analyze(a):
    if not math.isfinite(a.tolerance) or not 0 <= a.tolerance < 1:
        raise ValueError('tolerance must be in [0,1)')
    if a.rounds and (not all(a.rounds) or len(set(a.rounds)) != len(a.rounds)):
        raise ValueError('empty or duplicate round')
    data = {}
    cases = defaultdict(set)
    observed = set()
    for where, fields in rows(a.results, [*a.keys, *a.metrics]):
        scene, rnd, variant, *values = fields
        key = scene, rnd, variant
        check_key(data, key, where)
        data[key] = [number(v, where) for v in values]
        observed.add(rnd)
        cases[scene].add(variant)
    if not data:
        raise ValueError('no timing rows')
    rounds = a.rounds or sorted(observed)
    if set(rounds) != observed:
        raise ValueError(f'expected rounds {rounds}, got {sorted(observed)}')
    clocks = load_clocks(a)
    groups = []
    for scene, variants in sorted(cases.items()):
        if a.baseline not in variants or len(variants) < 2:
            raise ValueError(f'{scene}: need baseline and at least one candidate')
        for variant in sorted(variants - {a.baseline}):
            pairs = []
            for rnd in rounds:
                left, right = (scene, rnd, a.baseline), (scene, rnd, variant)
                for key in (left, right):
                    if key not in data:
                        raise ValueError(f'missing timing row {key}')
                clock = compare_clocks(clocks.get(left, {}), clocks.get(right, {}), a.tolerance)
                delta = {m: y - x for m, x, y in zip(a.metrics, data[left], data[right])}
                pairs.append(dict(round=rnd, delta=delta, clock=clock))
            summary = {m: summarize([p['delta'][m] for p in pairs]) for m in a.metrics}
            groups.append(dict(case=scene, candidate=variant, n=len(pairs),
                               clock_counts=Counter(p['clock']['status'] for p in pairs),
                               delta_all_rounds=summary, pairs=pairs))
    return dict(baseline=a.baseline, rounds=rounds, tolerance=a.tolerance,
                unused_clock_rows=len(clocks.keys() - data.keys()), groups=groups)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('results')
    p.add_argument('--baseline', default='C')
    p.add_argument('--keys', nargs=3, default=['case', 'round', 'path'], metavar=('CASE', 'ROUND', 'VARIANT'))
    p.add_argument('--metrics', nargs='+', default=['frame_median_ms', 'frame_p95_ms', 'frame_stddev_ms'])
    p.add_argument('--rounds', nargs='+', help='exact expected round labels')
    p.add_argument('--clocks')
    p.add_argument('--clock-case', default='scene')
    ids = p.add_mutually_exclusive_group()
    ids.add_argument('--run', default='run', help='ROUND-VARIANT column, split on first hyphen')
    ids.add_argument('--clock-keys', nargs=2, metavar=('ROUND', 'VARIANT'))
    p.add_argument('--state-cols', nargs=3, default=['pstate', 'graphics', 'memory'], metavar=('STATE', 'CORE', 'MEM'))
    p.add_argument('--tolerance', type=float, default=0.05, help='relative frequency tolerance vs baseline')
    p.add_argument('--strict-clocks', action='store_true', help='exit 3 on missing or mismatched clocks')
    a = p.parse_args(argv)
    try:
        report = analyze(a)
        print(json.dumps(report, allow_nan=False, indent=2))
    except (ValueError, OSError, csv.Error, OverflowError) as exc:
        p.error(str(exc))
    if a.strict_clocks and any(set(g['clock_counts']) != {'within_tolerance'} for g in report['groups']):
        return 3
    return 0


if __name__ == '__main__':
    sys.exit(main())
