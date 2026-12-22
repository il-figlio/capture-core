"""Run a data-only preset transform in a short-lived worker. Output is a v1 preset."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

# Isolated Python omits the script directory. Only restore the trusted CLI's own siblings.
if __name__ == '__main__' and not __package__:
    sys.path.append(str(Path(__file__).resolve().parent))

if __package__:
    from .sdk import LIMITS, MAX_BYTES, _unique, parse_preset
else:
    from sdk import LIMITS, MAX_BYTES, _unique, parse_preset


def parse_steps(data):
    if len(data) > MAX_BYTES:
        raise ValueError('transform exceeds 16 KiB')
    try:
        doc = json.loads(data.decode('utf-8'), object_pairs_hook=_unique)
    except RecursionError:
        raise ValueError('transform nesting too deep') from None
    if (not isinstance(doc, dict) or doc.keys() != {'version', 'kind', 'steps'}
            or type(doc['version']) is not int or doc['version'] != 1 or doc['kind'] != 'transform'):
        raise ValueError('expected a version 1 transform')
    steps = doc['steps']
    if not isinstance(steps, list) or not 1 <= len(steps) <= 32:
        raise ValueError('expected 1 to 32 steps')
    for step in steps:
        if (not isinstance(step, list) or len(step) != 3 or step[0] not in ('set', 'add', 'scale')
                or not isinstance(step[1], str) or step[1] not in LIMITS or type(step[2]) not in (int, float)
                or not -50000 <= step[2] <= 50000):
            raise ValueError('expected [set/add/scale, control, number from -50000 to 50000]')
    return steps


def transform(program, source):
    params = parse_preset(source)
    steps = parse_steps(program)
    message = json.dumps([params, steps, LIMITS], allow_nan=False).encode()
    try:
        result = subprocess.run(
            [sys.executable, '-I', '-B', '-S', str(Path(__file__).with_name('transform_worker.py'))],
            input=message, capture_output=True, timeout=3)
    except subprocess.TimeoutExpired:
        raise ValueError('transform timed out') from None
    if result.returncode:
        raise ValueError('a transform step exceeded the range of a control')
    return {'version': 1, 'kind': 'preset', 'params': parse_preset(result.stdout)}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('program', type=Path)
    parser.add_argument('source', type=Path)
    args = parser.parse_args()
    try:
        with args.program.open('rb') as program, args.source.open('rb') as source:
            print(json.dumps(transform(program.read(MAX_BYTES + 1), source.read(MAX_BYTES + 1)), indent=2))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
