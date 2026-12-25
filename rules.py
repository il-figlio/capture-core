"""Preview deterministic photo rules offline, or print a host dry-run request."""
import argparse
import json
from pathlib import Path
import re
import sys

# Isolated Python omits the script directory. Only restore the trusted CLI's own siblings.
if __name__ == '__main__' and not __package__:
    sys.path.append(str(Path(__file__).resolve().parent))

if __package__:
    from .sdk import LIMITS, _unique
else:
    from sdk import LIMITS, _unique

_SCHEMA = json.loads(Path(__file__).with_name('rules-v1.schema.json').read_text(encoding='utf-8'))
NUMBERS = frozenset(_SCHEMA['$defs']['numeric']['enum'])
TEXT = frozenset(_SCHEMA['$defs']['text']['enum'])
FIELDS = NUMBERS | TEXT
OPS = ('eq', 'gte', 'lte')
MAX_BYTES = 64 * 1024
MAX_ROWS_BYTES = 4 * 1024 * 1024
BATCH_SIZE = 500
MAX_TAGS = 32
_TAG = re.compile(r'[^\x00-\x1f\x7f]{1,64}')


def _check(ok, message):
    if not ok:
        raise ValueError(message)


def _decode(data, limit):
    _check(len(data) <= limit, f'input exceeds {limit} bytes')
    try:
        return json.loads(data.decode('utf-8'), object_pairs_hook=_unique)
    except RecursionError:
        raise ValueError('input nesting too deep') from None


def parse_rules(data: bytes, *, allow_legacy=False):
    """Validate the versioned document and return the two fields used by batch hosts."""
    doc = _decode(data, MAX_BYTES)
    if allow_legacy and isinstance(doc, dict) and doc.keys() == {'order', 'rules'}:
        validate(doc)
        return doc
    _check(isinstance(doc, dict) and doc.keys() == _SCHEMA['properties'].keys(),
           'expected only version, kind, order and rules')
    _check(type(doc['version']) in (int, float) and doc['version'] == 1 and doc['kind'] == 'rules',
           'expected a version 1 rules document')
    spec = dict(order=doc['order'], rules=doc['rules'])
    validate(spec)
    return spec


def _valid_id(value):
    return type(value) is int and 0 < value < 2**63


def preview_request(data: bytes, entry_ids):
    """Build a dry run for a selection provided separately by the host."""
    _check(isinstance(entry_ids, list) and 1 <= len(entry_ids) <= BATCH_SIZE
           and all(map(_valid_id, entry_ids)), 'select 1..500 positive signed 64-bit IDs')
    _check(len(set(entry_ids)) == len(entry_ids), 'duplicate ID')
    return dict(script_id='rule_plan', dry_run=True, entry_ids=list(entry_ids), params=parse_rules(data))


def _tags(values, limit=MAX_TAGS):
    _check(isinstance(values, list) and (limit is None or len(values) <= limit), f'expected up to {MAX_TAGS} tags')
    result = []
    for value in values:
        _check(isinstance(value, str) and _TAG.fullmatch(value.strip()), 'expected 1..64 printable characters')
        if value.strip() not in result:
            result.append(value.strip())
    return result


def _number(value):
    return type(value) in (int, float) and abs(value) < 2**63


def validate(spec):
    """Check a host rule specification. File authors should use parse_rules."""
    _check(isinstance(spec, dict) and set(spec) == {'order', 'rules'}, 'expected order and rules')
    order = spec['order']
    _check(isinstance(order, str) and order.removeprefix('-') in FIELDS, 'invalid order')
    rules = spec['rules']
    _check(isinstance(rules, list) and 1 <= len(rules) <= 32, 'expected 1..32 rules')
    names = set()
    for rule in rules:
        _check(isinstance(rule, dict) and set(rule) <= {'label', 'when', 'tags', 'edit'}, 'unknown rule key')
        label = rule.get('label')
        _check(_tags([label]) == [label] and label not in names, 'invalid or duplicate label')
        names.add(label)
        conditions = rule.get('when')
        _check(isinstance(conditions, list) and 1 <= len(conditions) <= 12, 'expected 1..12 conditions')
        for cond in conditions:
            _check(isinstance(cond, list) and len(cond) == 3, 'expected [field, operator, value]')
            key, op, value = cond
            _check(isinstance(key, str) and key in FIELDS and op in OPS, 'unknown field or comparison')
            if key in NUMBERS:
                _check(_number(value), 'bad number')
            else:
                _check(op == 'eq' and isinstance(value, str) and 0 < len(value) <= 256, 'bad text comparison')
        _tags(rule.get('tags', []))
        edit = rule.get('edit', {})
        _check(isinstance(edit, dict) and set(edit) <= LIMITS.keys(), 'expected numeric sliders only')
        for key, value in edit.items():
            low, high = LIMITS[key]
            _check(_number(value) and low <= value <= high, f'{key} must be between {low} and {high}')


def _known(row, key):
    # NaN is a missing measurement. Every comparison with it is false.
    value = row.get(key)
    return None if value != value else value


def matches(row, conditions):
    for key, op, goal in conditions:
        value = _known(row, key)
        if value is None or (op == 'eq' and value != goal) or (op == 'gte' and value < goal) or (op == 'lte' and value > goal):
            return False
    return True


def _scripts(hits):
    batches = {}
    edits = {}
    for hit in hits:
        if hit['tags']:
            key = ('bulk_curate', tuple(hit['tags']))
            batches.setdefault(key, []).append(hit['id'])
        if hit['edit']:
            # A unique rule label always has the same unblocked edit. Keep
            # canonical JSON keys so identical edits still merge across labels.
            label = hit['label']
            if label not in edits:
                edits[label] = json.dumps({'params': hit['edit']}, sort_keys=True)
            key = ('bulk_apply_recipe', edits[label])
            batches.setdefault(key, []).append(hit['id'])
    scripts = []
    for (name, payload), ids in batches.items():
        for i in range(0, len(ids), BATCH_SIZE):
            params = {'add_tags': list(payload)} if name == 'bulk_curate' else json.loads(payload)
            scripts.append(dict(script_id=name, params=params, entry_ids=ids[i:i+BATCH_SIZE], dry_run=True))
    return scripts


def plan(spec, rows):
    """Compute a first-match plan over supplied metadata. Never execute a script."""
    validate(spec)
    prepared = [(rule, _tags(rule.get('tags', []))) for rule in spec['rules']]
    order = spec['order']
    key = order.removeprefix('-')
    hits = []
    seen = set()
    for row in rows:
        _check(isinstance(row, dict) and _valid_id(row.get('id')) and row['id'] not in seen, 'duplicate or invalid ID')
        eid = row['id']
        seen.add(eid)
        for rule, rule_tags in prepared:
            if matches(row, rule['when']):
                break
        else:
            continue
        current = row.get('tags', [])
        # Rule tags have already passed _tags. Validate the row and count its
        # original tags, including duplicates. A full frame keeps its own tags
        # and gets no proposal. The other frames are unaffected.
        _tags(current, None)
        tags = [t for t in rule_tags if t not in current]
        tags_blocked = bool(tags) and len(current) + len(tags) > MAX_TAGS
        edit = rule.get('edit', {})
        protected = row.get('has_recipe', False) or row.get('flag') == 'reject'
        hits.append(dict(id=eid, label=rule['label'], sort=_known(row, key),
                         tags=[] if tags_blocked else tags, tags_blocked=tags_blocked,
                         edit={} if protected else dict(edit), edit_blocked=bool(protected and edit),
                         evidence={k: row[k] for k, _, _ in rule['when']}))
    hits.sort(key=lambda h: h['id'])
    known = sorted((h for h in hits if h['sort'] is not None), key=lambda h: h['sort'], reverse=order.startswith('-'))
    hits = known + [h for h in hits if h['sort'] is None]
    return dict(dry_run=True, count=len(hits), unmatched=len(seen)-len(hits), hits=hits, scripts=_scripts(hits))


def preview(data: bytes, frames: bytes):
    """Validate a synthetic metadata fixture before comparing any values."""
    spec = parse_rules(data)
    rows = _decode(frames, MAX_ROWS_BYTES)
    _check(isinstance(rows, list) and 1 <= len(rows) <= BATCH_SIZE, 'expected 1..500 frames')
    for row in rows:
        _check(isinstance(row, dict) and row.keys() <= FIELDS | {'id', 'tags', 'has_recipe'}, 'unknown frame field')
        for key in NUMBERS & row.keys():
            _check(row[key] is None or _number(row[key]), f'expected numeric {key}')
        for key in TEXT & row.keys():
            _check(row[key] is None or isinstance(row[key], str), f'expected text {key}')
        _check(type(row.get('has_recipe', False)) is bool, 'expected boolean has_recipe')
        if 'tags' in row:
            row['tags'] = _tags(row['tags'], None)
    return plan(spec, rows)


def _read(path, limit):
    with path.open('rb') as source:
        return source.read(limit + 1)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('pack', type=Path)
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument('--rows', type=Path, help='synthetic JSON metadata to evaluate locally')
    inputs.add_argument('--entries', nargs='+', type=int, help='entry IDs for a printed batch request')
    args = parser.parse_args()
    try:
        document = _read(args.pack, MAX_BYTES)
        result = (preview(document, _read(args.rows, MAX_ROWS_BYTES)) if args.rows
                  else preview_request(document, args.entries))
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2, allow_nan=False))
