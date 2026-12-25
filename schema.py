"""Build the portable preset schema from Capture Core's numeric controls."""
import argparse
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parent


def generate():
    output = subprocess.check_output(
        ['cargo', 'run', '--locked', '--offline', '--quiet', '--example', 'controls'],
        cwd=ROOT, text=True)
    controls = {}
    for line in output.splitlines():
        name, low, high = line.split('\t')
        controls[name] = dict(type='number', minimum=json.loads(low), maximum=json.loads(high))
    properties = {
        'version': {'const': 1},
        'kind': {'const': 'preset'},
        'params': dict(type='object', minProperties=1, additionalProperties=False, properties=controls),
    }
    return {
        '$schema': 'https://json-schema.org/draft/2020-12/schema',
        'title': 'Capture Core preset v1',
        'type': 'object', 'required': list(properties), 'additionalProperties': False,
        'properties': properties,
    }


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    if not (ROOT / 'Cargo.toml').is_file():
        parser.error('generate the schema in a source checkout')
    path = ROOT / 'preset-v1.schema.json'
    data = json.dumps(generate(), indent=2) + '\n'
    if args.check:
        if data != path.read_text(encoding='utf-8'):
            parser.error('schema is stale. Run python3 schema.py and review the diff')
    else:
        path.write_text(data, encoding='utf-8')
