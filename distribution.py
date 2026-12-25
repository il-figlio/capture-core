"""Check a private installation offline and identify the shared Core contract.

Checksums catch accidental changes. Authenticate the archive separately before
executing code from it. Neither a signature nor a version compatibility promise.
"""
import argparse
import hashlib
import importlib.util
import json
import marshal
import os
from pathlib import Path
import re
import subprocess
import sys

# Shared by the portable SDK and the embedded daemon. Only the SDK ships the
# Rust process adapter, so pixels.py and host-specific binaries stay outside it.
SHARED = ('__init__.py', 'cube.py', 'distribution.py', 'editorial.py', 'look.py', 'originals.py', 'recipes.py',
          'portable.py', 'receive.py', 'reconcile.py', 'registry.py', 'rgb16.py',
          'rules.py', 'sdk.py', 'transform.py', 'transform_worker.py', 'xmp.py')


def digest(data):
    return hashlib.sha256(data).hexdigest()


def checksums(files):
    return ''.join(f'{digest(files[k])}  {k}\n' for k in sorted(files)).encode()


def shared_digest(sums):
    common = {name: sha for name, sha in sums.items()
              if name in SHARED or name.endswith(('.json', '.cube'))}
    if not (set(SHARED) | {'registry.json', 'preset-v1.schema.json', 'rules-v1.schema.json'}) <= common.keys():
        raise ValueError('incomplete shared Core modules or schemas')
    return digest(''.join(f'{common[name]}  {name}\n' for name in sorted(common)).encode())


def _check_bytecode(path, root, sums):
    """Accept a cache only if this interpreter compiles the same code from the listed source."""
    match = re.fullmatch(r'(.+)\.' + re.escape(sys.implementation.cache_tag or '') + r'(?:\.opt-([12]))?\.pyc', path.name)
    source = path.parent.parent / f'{match[1]}.py' if match else path
    try:
        if not match or source.relative_to(root).as_posix() not in sums:
            raise ValueError
        data = path.read_bytes()
        code = compile(source.read_bytes(), str(source), 'exec', dont_inherit=True, optimize=int(match[2] or 0))
        if data[:4] != importlib.util.MAGIC_NUMBER or marshal.loads(data[16:]) != code:
            raise ValueError
    except (EOFError, SyntaxError, TypeError, ValueError):
        raise ValueError(f'unverified bytecode: {path.name}. Delete __pycache__ and run Python with -B') from None


def verify(root, *, app=False):
    """Verify regular packaged files and return comparable release identifiers."""
    root = Path(root).resolve(strict=True)
    manifest = root / 'SHA256SUMS'
    if manifest.is_symlink() or not manifest.is_file():
        raise ValueError('package has no regular SHA256SUMS')
    data = manifest.read_bytes()
    sums = {}
    for line in data.decode('utf-8').splitlines():
        match = re.fullmatch(r'([0-9a-f]{64})  ([A-Za-z0-9_./-]+)', line)
        if not match:
            raise ValueError('invalid checksum line')
        sha, name = match.groups()
        if name in sums or name == 'SHA256SUMS' or any(p in ('', '.', '..') for p in name.split('/')):
            raise ValueError(f'invalid or duplicate file name: {name}')
        sums[name] = sha

    binary = '.build/capture-render' if app else 'bin/capture-pixels'
    required = {'REVISION', 'studio_d/__main__.py', 'studio_d/web/index.html',
                'studio_d/web/app.css', 'studio_d/web/app.js'} if app else {'pixels.py'}
    if not (required | {binary}) <= sums.keys():
        raise ValueError('incomplete installation')
    for name, expected in sums.items():
        path = root / name
        if (path.resolve() != path or not path.is_file() or digest(path.read_bytes()) != expected):
            raise ValueError(f'file missing or changed: {name}')
    if not os.access(root / binary, os.X_OK):
        raise ValueError(f'worker is not executable: {binary}')
    for path in root.rglob('*'):
        if path.is_symlink():
            raise ValueError(f'unexpected link: {path.name}')
        if path.is_dir() or path == manifest or path.name == '.DS_Store':
            continue
        name = path.relative_to(root).as_posix()
        if name in sums:
            continue
        if path.parent.name == '__pycache__' and path.suffix == '.pyc':
            _check_bytecode(path, root, sums)
        else:
            raise ValueError(f'unlisted file: {name}')

    shared = {key.removeprefix('capture_core/'): val for key, val in sums.items() if key.startswith('capture_core/')} if app else sums
    result = dict(manifest_sha256=digest(data), core_sha256=shared_digest(shared), worker_sha256=sums[binary])
    if app:
        revision = (root / 'REVISION').read_text().strip()
        if not re.fullmatch(r'[0-9a-f]{40}', revision):
            raise ValueError('invalid release revision')
        result.update(revision=revision, ui_sha256=sums['studio_d/web/app.js'])
    return result


def _probe():
    """Run only in an isolated interpreter in the verified standalone runtime."""
    stage = 'installed modules'
    try:
        import pixels
        import registry
        import rules
        import sdk

        stage = 'registry'
        assets = {}
        for row in registry.catalog():
            data = registry.read_item(row)
            registry.validate(row['kind'], data)
            assets[row['id']] = data

        stage = 'silver-mono preset'
        preset = assets['silver-mono']
        request = sdk.preview_request(preset, [7])
        if (not request['dry_run'] or request['entry_ids'] != [7] or
                request['params']['params']['saturation'] != -100):
            raise ValueError

        stage = 'triage rules'
        sample = b'[{"id":7,"rating":4,"width":3000},{"id":8,"rating":3,"width":3000}]'
        plan = rules.preview(assets['triage'], sample)
        if (not plan['dry_run'] or plan['unmatched'] != 1 or
                [(hit['id'], hit['tags']) for hit in plan['hits']] != [(7, ['review:print'])]):
            raise ValueError

        stage = 'worker measurement'
        frame = bytes([255, 0, 0, 47]) * 256
        if pixels.measure(16, 16, frame)['at_max_pct'] != [100, 0, 0]:
            raise ValueError
        stage = 'worker rendering'
        mono = pixels.render(16, 16, frame, preset)
        if not (0 < mono[0] < 255 and mono == bytes([mono[0]] * 3 + [47]) * 256):
            raise ValueError
        stage = 'worker color table'
        cube = Path('examples/swap-rb.cube').read_bytes()
        if pixels.apply_cube(16, 16, frame, cube) != bytes([0, 0, 255, 47]) * 256:
            raise ValueError
    except (ImportError, SyntaxError, ValueError, KeyError, OSError, subprocess.TimeoutExpired):
        return dict(ok=False, stage=stage)
    return dict(ok=True, registry=len(assets), rules='triage', preset='silver-mono',
                worker=['measure', 'render', 'cube'])


def self_test(root):
    """Verify an already trusted standalone installation and exercise its own code."""
    root = Path(root).resolve(strict=True)
    report = verify(root)
    # Avoid importing any modules from the calling process or source checkout.
    # Each of the three adapter calls already limits its child to 60 seconds.
    script = ('import sys, json; sys.path.insert(0, "."); '
              'from distribution import _probe; print(json.dumps(_probe()))')
    try:
        result = subprocess.run([sys.executable, '-I', '-B', '-S', '-c', script], cwd=root,
                                capture_output=True, check=True, timeout=190)
        probe = json.loads(result.stdout)
    except subprocess.TimeoutExpired:
        raise ValueError('self-test timed out') from None
    except (subprocess.CalledProcessError, ValueError):
        raise ValueError('self-test failed to run installed modules') from None
    if not isinstance(probe, dict) or probe.get('ok') is not True:
        stage = probe.get('stage', 'runtime') if isinstance(probe, dict) else 'runtime'
        raise ValueError(f'self-test failed at {stage}')
    return dict(report, self_test=probe)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('directory', type=Path, nargs='?', default=Path(__file__).resolve().parent)
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument('--app', action='store_true', help='Check the CaptureOnce installation root')
    mode.add_argument('--self-test', action='store_true', help='Exercise the trusted standalone Core runtime')
    args = cli.parse_args()
    try:
        result = self_test(args.directory) if args.self_test else verify(args.directory, app=args.app)
        print(json.dumps(result, sort_keys=True))
    except (OSError, ValueError) as exc:
        cli.error(str(exc))


if __name__ == '__main__':
    main()
