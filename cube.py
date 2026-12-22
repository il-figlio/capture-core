"""Validate display-referred .cube 3D tables and compile red-fastest float32 samples."""
import argparse
import base64
from dataclasses import dataclass
import hashlib
import io
import json
from pathlib import Path
import re
import struct

MAX_BYTES = 16 * 1024 * 1024
MAX_SIZE = 65
# Little-endian dimension, input domain, then RGBA float32 rows, alpha one.
HEADER = struct.Struct('<4sI6f')
ROW = struct.Struct('<4f')
NUMBER = re.compile(r'[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?')


@dataclass(frozen=True)
class Cube:
    size: int
    low: tuple
    high: tuple
    blob: bytes

    @property
    def id(self):
        digest = hashlib.sha256(self.blob).digest()
        return 'cube:' + base64.b32encode(digest).decode().rstrip('=').lower()

    def summary(self):
        return dict(id=self.id, size=self.size, low=self.low, high=self.high)


def _domain(low, high):
    if any(not (-16 <= a < b <= 16 and b - a >= 1e-5) for a, b in zip(low, high)):
        raise ValueError('Each input domain must increase by at least 0.00001 within [-16,16]')


def restore(blob, expected_id):
    """Recheck a previously compiled, content-addressed table before giving it to a worker."""
    if not isinstance(blob, bytes) or len(blob) < HEADER.size:
        raise ValueError('Missing table data')
    magic, size, *limits = HEADER.unpack_from(blob)
    if (magic != b'CCL1' or not 2 <= size <= MAX_SIZE or len(blob) != HEADER.size + ROW.size * size**3):
        raise ValueError('Invalid table layout')
    table = Cube(size, tuple(limits[:3]), tuple(limits[3:]), blob)
    _domain(table.low, table.high)
    if table.id != expected_id:
        raise ValueError('Color table does not match the saved look')
    return table


def _values(parts, n, line):
    if len(parts) != n or not all(len(p) <= 48 and NUMBER.fullmatch(p) for p in parts):
        raise ValueError(f'Line {line} requires {n} decimal values')
    values = tuple(map(float, parts))
    if any(not -16 <= v <= 16 for v in values):
        raise ValueError(f'Line {line} has a nonfinite or out-of-range sample')
    return values


def parse(data):
    if not isinstance(data, bytes) or not 0 < len(data) <= MAX_BYTES:
        raise ValueError('Expected up to 16 MiB of .cube data')
    size = count = 0
    seen = set()
    low, high = (0.,) * 3, (1.,) * 3
    output = bytearray(HEADER.size)
    with io.TextIOWrapper(io.BytesIO(data), encoding='utf-8-sig') as text:
        for line, raw in enumerate(text, 1):
            if len(raw) > 4096 or '\0' in raw:
                raise ValueError(f'Invalid line {line}')
            parts = raw.split('#', 1)[0].split()
            if not parts:
                continue
            key = parts[0]
            if key in ('TITLE', 'LUT_3D_SIZE', 'DOMAIN_MIN', 'DOMAIN_MAX', 'LUT_3D_INPUT_RANGE'):
                if count or key in seen:
                    raise ValueError(f'Duplicate or misplaced {key} on line {line}')
                seen.add(key)
                if key == 'TITLE':
                    continue  # Non-operative text never becomes a label or a path.
                if key == 'LUT_3D_SIZE':
                    if len(parts) != 2 or not re.fullmatch('[0-9]{1,2}', parts[1]) or not 2 <= int(parts[1]) <= MAX_SIZE:
                        raise ValueError('Expected LUT_3D_SIZE from 2 to 65')
                    size = int(parts[1])
                elif key == 'LUT_3D_INPUT_RANGE':
                    a, b = _values(parts[1:], 2, line)
                    low, high = (a,) * 3, (b,) * 3
                elif key == 'DOMAIN_MIN':
                    low = _values(parts[1:], 3, line)
                else:
                    high = _values(parts[1:], 3, line)
            else:
                if not size:
                    raise ValueError(f'Expected LUT_3D_SIZE before line {line}. 1D and shaper tables are unsupported')
                if count >= size**3:
                    raise ValueError('Extra rows after the 3D table')
                output.extend(ROW.pack(*_values(parts, 3, line), 1.0))
                count += 1
    if not size or count != size**3:
        raise ValueError(f'Incomplete 3D table ({count} rows)')
    if 'LUT_3D_INPUT_RANGE' in seen and seen.intersection(('DOMAIN_MIN', 'DOMAIN_MAX')):
        raise ValueError('Use only one domain convention')
    HEADER.pack_into(output, 0, b'CCL1', size, *low, *high)
    limits = HEADER.unpack_from(output)[2:]
    _domain(limits[:3], limits[3:])
    return Cube(size, limits[:3], limits[3:], bytes(output))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('table', type=Path)
    args = parser.parse_args()
    try:
        with args.table.open('rb') as source:
            print(json.dumps(parse(source.read(MAX_BYTES + 1)).summary()))
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
