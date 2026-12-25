"""Check a local catalog, copy reviewed JSON or evaluate a numerical model offline."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sys
import tempfile

# Isolated Python omits the script directory. Only restore the trusted CLI's own siblings.
if __name__ == '__main__' and not __package__:
    sys.path.append(str(Path(__file__).resolve().parent))

if __package__:
    from .recipes import _publish
    from .sdk import parse_preset, _unique
    from .rules import parse_rules
    from .transform import parse_steps
else:
    from recipes import _publish
    from sdk import parse_preset, _unique
    from rules import parse_rules
    from transform import parse_steps

ROOT = Path(__file__).resolve().parent
INDEX = ROOT / 'registry.json'
FOLDERS = {'preset': 'examples', 'transform': 'examples/transforms', 'rules': 'examples/rules',
           'model': 'examples/models', 'dataset': 'examples/datasets'}
MAX_BYTES = 512 * 1024
BASELINE = dict(detail=10, shadow=0.6, highlight=0.6, exposure=1 / 12)
BOUNDS = dict(sharpness=1040400, shadow_clip=100, highlight_clip=100, brightness=255)


def _read(path):
    with path.open('rb') as source:
        data = source.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError('file exceeds 512 KiB')
    return data


def _decode(data):
    try:
        return json.loads(data.decode('utf-8'), object_pairs_hook=_unique)
    except RecursionError:
        raise ValueError('excessive JSON nesting') from None


def _numbers(values, bounds):
    if (not isinstance(values, dict) or values.keys() != bounds.keys()
            or any(type(v) not in (int, float) or not 0 <= v <= bounds[k] for k, v in values.items())):
        raise ValueError('missing or invalid numeric fields')


def validate(kind, data):
    if len(data) > MAX_BYTES:
        raise ValueError('file exceeds 512 KiB')
    if kind == 'preset':
        return parse_preset(data)
    if kind == 'rules':
        return parse_rules(data)
    if kind == 'transform':
        return parse_steps(data)
    doc = _decode(data)
    field = 'weights' if kind == 'model' else 'pairs'
    if (kind not in ('model', 'dataset') or not isinstance(doc, dict)
            or doc.keys() != {'version', 'kind', field} or doc['kind'] != kind
            or type(doc['version']) is not int or doc['version'] != 1):
        raise ValueError('expected a v1 model or dataset')
    if kind == 'model':
        _numbers(doc['weights'], dict.fromkeys(BASELINE, 100))
        if not any(doc['weights'].values()):
            raise ValueError('at least one weight must be positive')
        return doc['weights']
    pairs = doc['pairs']
    if not isinstance(pairs, list) or not 1 <= len(pairs) <= 500:
        raise ValueError('expected 1 to 500 synthetic pairs')
    for pair in pairs:
        if (not isinstance(pair, dict) or pair.keys() != {'left', 'right', 'pick'}
                or pair['pick'] not in ('left', 'right')):
            raise ValueError('expected left, right and a preferred side')
        for side in ('left', 'right'):
            _numbers(pair[side], BOUNDS)
            if pair[side]['shadow_clip'] + pair[side]['highlight_clip'] > 100.0001:
                raise ValueError('total clipping exceeds 100%')
    return pairs


def _item_path(row):
    if (not isinstance(row, dict) or row.keys() != {'id', 'name', 'kind', 'sha256', 'version'}
            or type(row['version']) is not int or row['version'] != 1
            or not isinstance(row['kind'], str) or row['kind'] not in FOLDERS
            or not isinstance(row['id'], str) or not re.fullmatch('[a-z0-9][a-z0-9-]{0,47}', row['id'])
            or not isinstance(row['name'], str) or not row['name'].isprintable()
            or not 1 <= len(row['name']) <= 80 or row['name'] != row['name'].strip()
            or not isinstance(row['sha256'], str) or not re.fullmatch('[a-f0-9]{64}', row['sha256'])):
        raise ValueError('invalid registry entry')
    path = ROOT / FOLDERS[row['kind']] / (row['id'] + '.json')
    if path.resolve() != path or not path.is_file():
        raise ValueError('expected a regular file inside the appropriate examples folder')
    return path


def catalog():
    rows = _decode(_read(INDEX))
    if not isinstance(rows, list):
        raise ValueError('expected a registry array')
    found = set()
    for row in rows:
        _item_path(row)
        if row['id'] in found:
            raise ValueError('duplicate registry entry')
        found.add(row['id'])
    return rows


def read_item(row):
    data = _read(_item_path(row))
    if hashlib.sha256(data).hexdigest() != row['sha256']:
        raise ValueError(f"unexpected contents for {row['id']}")
    return data


def bundled_presets():
    return [dict(id=row['id'], name=row['name'], params=parse_preset(read_item(row)))
            for row in catalog() if row['kind'] == 'preset']


def _lookup(key, kind=None):
    for row in catalog():
        if row['id'] == key and (kind is None or row['kind'] == kind):
            return row
    raise ValueError('unknown registry ID or incorrect kind')


def _inside_package(directory):
    """Recognize a standalone runtime, a pip install or an app with an embedded Core, including aliases."""
    directory = directory.resolve()
    for root in (directory, *directory.parents):
        # A signed app also seals resources outside either runtime's manifest.
        if root.suffix.lower() == '.app' and (root / 'Contents').is_dir():
            return True
        if root.name == 'capture_core' and any(root.parent.glob('capture_core-*.dist-info')):
            return True
        if (root / 'SHA256SUMS').is_file() and (
                (root / 'registry.json').is_file() or (root / 'studio_d/__main__.py').is_file()):
            return True
    return False


def _user_directory():
    if sys.platform == 'darwin':
        return Path.home() / 'Library/Application Support/Capture Core/Extensions'
    data = Path(os.environ.get('XDG_DATA_HOME', ''))
    if not data.is_absolute():
        data = Path.home() / '.local/share'
    return data / 'capture-core/extensions'


def install(key, directory=None):
    row = _lookup(key)
    data = read_item(row)
    validate(row['kind'], data)
    use_default = directory is None and _inside_package(ROOT)
    if directory is None:
        directory = _user_directory() if use_default else Path.cwd()
    directory = Path(directory)
    if _inside_package(directory):
        raise ValueError('choose an extension directory outside the installed package')
    if use_default:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    destination = directory / (row['id'] + '.json')
    _publish(destination, data)
    return destination


def register(path, name):
    """Add one validated file in this checkout. Existing IDs cannot be updated."""
    if _inside_package(ROOT):
        raise ValueError('register extensions in a source checkout')
    path = path.absolute()
    if path not in (ROOT / folder / path.name for folder in FOLDERS.values()) or not path.is_file():
        raise ValueError('place the file in an examples folder first')
    if path.resolve() != path or path.suffix != '.json':
        raise ValueError('expected a regular JSON file')
    data = _read(path)
    doc = _decode(data)
    if not isinstance(doc, dict):
        raise ValueError('expected a JSON object')
    entry = dict(id=path.stem, name=name, kind=doc.get('kind'), version=1, sha256=hashlib.sha256(data).hexdigest())
    if _item_path(entry) != path:
        raise ValueError('unexpected folder for this kind')
    validate(entry['kind'], data)
    rows = catalog()
    if any(row['id'] == entry['id'] for row in rows):
        raise ValueError('duplicate registry entry')
    for row in rows:
        validate(row['kind'], read_item(row))
    encoded = (json.dumps(rows + [entry], indent=2) + '\n').encode()
    if len(encoded) > MAX_BYTES:
        raise ValueError('registry would exceed 512 KiB')
    with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
        new = Path(tmp) / 'registry.json'
        new.write_bytes(encoded)
        new.replace(INDEX)
    return entry


def _score(weights, frame):
    return round(weights['detail'] * math.log1p(frame['sharpness'])
                 - weights['shadow'] * frame['shadow_clip'] - weights['highlight'] * frame['highlight_clip']
                 - weights['exposure'] * abs(frame['brightness'] - 128), 3)


def evaluate(model, dataset):
    candidate = _lookup(model, 'model')
    fixture = _lookup(dataset, 'dataset')
    weights = validate('model', read_item(candidate))
    pairs = validate('dataset', read_item(fixture))

    def assess(w):
        choices = []
        for pair in pairs:
            a, b = (_score(w, pair[side]) for side in ('left', 'right'))
            choices.append('left' if a > b else 'right' if b > a else 'tie')
        return dict(correct=sum(p['pick'] == c for p, c in zip(pairs, choices)),
                    ties=choices.count('tie'), choices=choices)

    return dict(model=candidate, dataset=fixture, pairs=len(pairs), baseline=assess(BASELINE),
                candidate=assess(weights), applied=False)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group()
    action.add_argument('--install', metavar='ID')
    action.add_argument('--register', type=Path, metavar='FILE')
    action.add_argument('--evaluate', nargs=2, metavar=('MODEL', 'DATASET'))
    parser.add_argument('--name', help='display name for a new registry entry')
    parser.add_argument('--directory', type=Path,
                        help='existing destination for --install (default: user data in a package, cwd in source)')
    args = parser.parse_args()
    if bool(args.register) != (args.name is not None):
        parser.error('--register and --name are required together')
    try:
        if args.install:
            print(install(args.install, args.directory))
        elif args.register:
            print(json.dumps(register(args.register, args.name), indent=2))
        elif args.evaluate:
            print(json.dumps(evaluate(*args.evaluate), indent=2))
        else:
            for item in catalog():
                validate(item['kind'], read_item(item))
                print(item['id'], item['kind'], item['name'], sep='\t')
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
