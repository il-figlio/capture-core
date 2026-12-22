"""Measure the offline rules planner on reproducible synthetic camera metadata."""
import gc
import hashlib
import json
from pathlib import Path
from statistics import median
import sys
from time import perf_counter_ns

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import rules

RUNS = 14


def frame(i):
    return dict(id=i, ext='raf' if i % 7 else 'jpg', width=6000, height=4000,
                iso=(1600, 6400, 12800, 4000, 8000)[i % 5], rating=i % 6,
                flag='reject' if i % 31 == 0 else 'pick' if i % 11 == 0 else 'none',
                has_recipe=i % 13 == 0,
                tags=['review:noise', 'landscape'] if i % 17 == 0 else ['travel', 'bw'] if i % 9 == 0 else [],
                taken_at=f'2026-07-{i % 28 + 1:02d}T06:00:00')


def main():
    spec = rules.parse_rules((ROOT / 'examples/rules/triage.json').read_bytes())
    rows = [frame(i) for i in range(1, 41017)]
    timings = []
    digest = None
    for _ in range(RUNS):
        gc.collect()
        start = perf_counter_ns()
        plan = rules.plan(spec, rows)
        timings.append((perf_counter_ns() - start) / 1_000_000)
        payload = json.dumps(plan, separators=(',', ':'), allow_nan=False).encode('ascii')
        current = hashlib.sha256(payload).hexdigest()
        if digest is not None and current != digest:
            raise RuntimeError('Triage output changed between runs')
        digest = current
        hits, scripts = plan['count'], len(plan['scripts'])
        del plan, payload
    print(json.dumps(dict(rows=len(rows), runs=RUNS, median_ms=round(median(timings), 2),
                          hits=hits, scripts=scripts, sha256=digest)))


if __name__ == '__main__':
    main()
