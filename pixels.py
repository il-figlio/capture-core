"""Use Capture Core on one tightly packed raw sRGB frame, with no third-party packages."""
import argparse
import errno
import json
import os
from pathlib import Path
import subprocess
import sys

# Isolated Python omits the script directory. Only restore the trusted CLI's own siblings.
if __name__ == '__main__' and not __package__:
    sys.path.append(str(Path(__file__).resolve().parent))

if __package__:
    from . import cube
    from .sdk import MAX_BYTES, parse_preset
else:
    import cube
    from sdk import MAX_BYTES, parse_preset

ROOT = Path(__file__).resolve().parent
TARGET = Path(os.environ.get('CARGO_TARGET_DIR', ROOT / 'target'))
_NAME = 'capture-pixels.exe' if os.name == 'nt' else 'capture-pixels'
_PACKAGED = ROOT / 'bin' / _NAME
BINARY = _PACKAGED if _PACKAGED.is_file() else TARGET / 'debug' / _NAME


def _length(op, width, height):
    if (type(width) is not int or type(height) is not int or min(width, height) < 1
            or width * height > 16 * 1024 * 1024):
        raise ValueError('expected positive dimensions and at most 16777216 pixels')
    if op == 'measure' and not (16 <= width <= 512 and 16 <= height <= 512):
        raise ValueError('measurement requires dimensions of 16 to 512 pixels')
    return width * height * 4


def _call(binary, op, width, height, frame, settings, prefix=b""):
    expected = _length(op, width, height)
    if len(frame) != expected:
        raise ValueError(f'expected {expected} bytes')
    args = [binary, op, str(width), str(height), *settings]
    try:
        proc = subprocess.run(args, input=prefix + frame if prefix else frame, capture_output=True, timeout=60)
    except FileNotFoundError:
        raise FileNotFoundError(
            errno.ENOENT, 'Capture Core worker not installed. The Python wheel does not include it. Build it with '
            'cargo build --release --bin capture-pixels and pass its path as binary= or --binary',
            str(binary)) from None
    if proc.returncode:
        raise ValueError(proc.stderr.decode(errors='replace').strip())
    return proc.stdout


def render(width, height, rgba, preset, *, binary=BINARY):
    """Render unassociated RGBA8 bytes with a v1 UTF-8 preset supplied as bytes."""
    params = parse_preset(preset)
    edits = [f'{name}={value}' for name, value in params.items()]
    result = _call(binary, 'render', width, height, rgba, edits)
    if len(result) != len(rgba):
        raise ValueError('wrong render length')
    return result


def apply_cube(width, height, rgba, data, *, amount=1.0, binary=BINARY):
    """Blend a UTF-8 .cube table into straight sRGB RGBA8, preserving alpha."""
    if type(amount) not in (int, float) or not 0 <= amount <= 1:
        raise ValueError('amount must be a number between 0 and 1')
    blob = cube.parse(data).blob
    settings = [str(len(blob))]
    if amount != 1:
        settings += ['--amount', str(amount)]
    result = _call(binary, 'cube', width, height, rgba, settings, blob)
    if len(result) != len(rgba):
        raise ValueError('wrong render length')
    return result


def measure(width, height, rgbx, *, binary=BINARY):
    """Measure a decoded thumbnail. Ignore the fourth channel."""
    result = json.loads(_call(binary, 'measure', width, height, rgbx, []))
    if not isinstance(result, dict) or result.get('version') != 1:
        raise ValueError('unexpected measurement version')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--binary', type=Path, default=BINARY)
    parser.add_argument('operation', choices=['render', 'measure', 'cube'])
    parser.add_argument('width', type=int)
    parser.add_argument('height', type=int)
    parser.add_argument('--preset', type=Path, help='required for render only')
    parser.add_argument('--cube', type=Path, help='3D table for cube only')
    parser.add_argument('--amount', type=float, help='table strength from 0 to 1 (default 1, cube only)')
    args = parser.parse_args()
    if args.amount is not None and (args.operation != 'cube' or not 0 <= args.amount <= 1):
        parser.error('--amount must be between 0 and 1 and is for cube only')
    if (args.operation == 'cube') != bool(args.cube):
        parser.error('provide --cube for cube only')
    if (args.operation == 'render') != bool(args.preset):
        parser.error('provide --preset for render only')
    try:
        size = _length(args.operation, args.width, args.height)
        if args.cube:
            with args.cube.open('rb') as f:
                table = f.read(cube.MAX_BYTES + 1)
            frame = sys.stdin.buffer.read(size + 1)
            amount = 1.0 if args.amount is None else args.amount
            sys.stdout.buffer.write(apply_cube(args.width, args.height, frame, table, amount=amount, binary=args.binary))
        elif args.preset:
            with args.preset.open('rb') as f:
                program = f.read(MAX_BYTES + 1)
            data = render(args.width, args.height, sys.stdin.buffer.read(size + 1), program, binary=args.binary)
            sys.stdout.buffer.write(data)
        else:
            record = measure(args.width, args.height, sys.stdin.buffer.read(size + 1), binary=args.binary)
            print(json.dumps(record, allow_nan=False))
    except (ValueError, OSError, subprocess.TimeoutExpired) as error:
        parser.error(str(error))


if __name__ == '__main__':
    main()
