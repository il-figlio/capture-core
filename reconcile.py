"""Match two metadata snapshots of one folder on one verified volume. No filesystem access."""
from collections import Counter
import math
import re


def _version(row):
    if not isinstance(row, dict):
        raise ValueError('Expected a metadata object')
    path, inode, birth = row.get('path'), row.get('inode'), row.get('birth')
    size, mtime, links = row.get('size'), row.get('mtime_ns'), row.get('links')
    if (not isinstance(path, str) or '\0' in path or
            any(part in ('', '.', '..') for part in path.split('/'))):
        raise ValueError('Expected a relative POSIX path')
    if not isinstance(inode, str) or not re.fullmatch('[1-9][0-9]*', inode):
        raise ValueError('Expected a positive decimal inode string')
    if birth != '':
        try:
            stamp = float.fromhex(birth)
        except (TypeError, ValueError, OverflowError):
            raise ValueError('Invalid birth time') from None
        if not math.isfinite(stamp) or stamp.hex() != birth:
            raise ValueError('Invalid birth time')
    if type(size) is not int or size < 0 or type(mtime) is not int or type(links) is not int or links < 1:
        raise ValueError('Expected byte size, modification time in nanoseconds and link count')
    digest = row.get('sha256')
    if 'sha256' in row and (not isinstance(digest, str) or not re.fullmatch('[0-9a-f]{64}', digest)):
        raise ValueError('Expected a lowercase hexadecimal SHA-256 digest')
    return inode, birth, size, mtime, digest


def _index(index, key, row):
    # Never break an identity tie by row order. None records an ambiguous match.
    index[key] = None if key in index else row


def match(previous, observed):
    """Return a deterministic ID retention plan. Scope both lists to the same root before calling.

    Matching metadata cannot prove byte equality. A retired entry can return to its
    original path, or to a new path under the same strict conditions as an active move.
    """
    if not isinstance(previous, list) or not isinstance(observed, list):
        raise ValueError('Expected previous and observed lists')
    active, retired, by_version = {}, {}, {}
    ids = set()
    # Retired entries that predate digest tracking have no verifiable bytes.
    # They cannot match a current file with a digest. Never downgrade a live row.
    verified = any(isinstance(row, dict) and 'sha256' in row
                   for group in (previous, observed) for row in group)
    for row in previous:
        version = _version(row)
        entry = row.get('id')
        if type(entry) is not int or entry <= 0 or entry in ids or type(row.get('active')) is not bool:
            raise ValueError('Expected distinct positive IDs and boolean active flags')
        if verified and row['active'] and 'sha256' not in row:
            raise ValueError('Missing SHA-256 for an active file')
        ids.add(entry)
        _index(active if row['active'] else retired, (row['path'], version), row)
        _index(by_version, version, row)

    current = {}
    for row in observed:
        version = _version(row)
        if verified and 'sha256' not in row:
            raise ValueError('Missing SHA-256 for an observed file')
        if row['path'] in current:
            raise ValueError('Duplicate observed path')
        current[row['path']] = version
    counts = Counter(current.values())

    keep, move, restore, add = {}, {}, {}, []
    for row in observed:
        path = row['path']
        version = current[path]
        key = (path, version)
        if key in active or key in retired:
            # An exact active match wins over any historical copies of the same path.
            prior = active.get(key, retired.get(key))
        else:
            # Count ALL names, including those already kept. A remaining hard link
            # or a stale duplicate should never look like a unique rename.
            prior = by_version.get(version)
            if (not row['birth'] or row['links'] != 1 or counts[version] != 1
                    or prior is None or prior['links'] != 1):
                prior = None
        if prior is None:
            add.append(path)
        elif not prior['active']:
            restore[prior['id']] = path
        elif prior['path'] == path:
            keep[prior['id']] = path
        else:
            move[prior['id']] = path

    retire = sorted(r['id'] for r in previous if r['active'] and r['id'] not in keep and r['id'] not in move)
    return dict(keep=dict(sorted(keep.items())), move=dict(sorted(move.items())),
                restore=dict(sorted(restore.items())), add=sorted(add), retire=retire)
