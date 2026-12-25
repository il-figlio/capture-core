"""Build and exercise a private, host-specific Capture Core runtime using only Cargo and Python."""
import argparse
import gzip
import hashlib
import io
import os
from pathlib import Path
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory

if __package__:
    from . import distribution, macos_sign, registry
else:
    import distribution
    import macos_sign
    import registry

ROOT = Path(__file__).resolve().parent
MODULES = ('LICENSE', 'XMP.md', '.agents/skills/capture-core/SKILL.md', '.agents/skills/capture-core/agents/openai.yaml',
           'examples/rules/frames.json', 'RULES.md', 'EXTENSIONS.md', 'PIXELS.md', 'ANALYSIS.md',
           'distribution.py', '__init__.py', 'portable.py', 'receive.py', 'reconcile.py', 'rgb16.py', 'editorial.py', 'look.py', 'originals.py', 'recipes.py',
           'cube.py', 'examples/swap-rb.cube', 'pixels.py', 'sdk.py', 'rules.py', 'registry.py', 'transform.py',
           'transform_worker.py', 'xmp.py', 'registry.json', 'preset-v1.schema.json', 'rules-v1.schema.json')
EXE = 'bin/capture-pixels'


def contents(tmp, *, signing=None):
    # A fresh target prevents a local debug build from satisfying the release test.
    subprocess.run(['cargo', 'build', '--offline', '--locked', '--release', '--bin', 'capture-pixels',
                    '--target-dir', tmp / 'target'], check=True, cwd=ROOT)
    worker = tmp / 'target/release/capture-pixels'
    if signing is not None:
        macos_sign.sign(worker, macos_sign.CORE_IDENTIFIER, **signing)
    files = {EXE: worker.read_bytes()}
    for name in MODULES:
        path = ROOT / name
        if path.resolve() != path or not path.is_file():
            raise ValueError(f'unexpected runtime input {name}')
        files[name] = path.read_bytes()
    for row in registry.catalog():
        data = registry.read_item(row)
        registry.validate(row['kind'], data)
        files[f"{registry.FOLDERS[row['kind']]}/{row['id']}.json"] = data
    files['SHA256SUMS'] = distribution.checksums(files)
    return files


def pack(files):
    buffer = io.BytesIO()
    with gzip.GzipFile(fileobj=buffer, mode='wb', mtime=0) as gz:
        with tarfile.open(fileobj=gz, mode='w|') as tar:
            for name in sorted(files):
                info = tarfile.TarInfo('capture_core/' + name)
                info.mode = 0o755 if name == EXE else 0o644
                info.size = len(files[name])
                tar.addfile(info, io.BytesIO(files[name]))
    return buffer.getvalue()


def verify(tmp, artifact, files):
    stage = tmp / 'Côte 写真.app/Contents/Resources/Runtime'
    with tarfile.open(fileobj=io.BytesIO(artifact), mode='r:gz') as tar:
        if tar.getnames() != ['capture_core/' + name for name in sorted(files)]:
            raise ValueError('unexpected runtime contents')
        for name, data in files.items():
            info = tar.getmember('capture_core/' + name)
            if not info.isfile() or tar.extractfile(info).read() != data:
                raise ValueError(f'invalid runtime member {name}')
            out = stage / info.name
            out.parent.mkdir(exist_ok=True, parents=True)
            out.write_bytes(data)
            out.chmod(info.mode)
    release = distribution.verify(stage / 'capture_core')
    print(f"Shared Core SHA256 {release['core_sha256']}")
    # Exercise the actual installed package with no checkout, user packages or toolchain on PATH.
    # Rehearse a sealed read-only application resource tree, including a non-ASCII path.
    paths = [stage, *stage.rglob('*')]
    try:
        for path in paths:
            path.chmod(0o555 if path.is_dir() or path.name == 'capture-pixels' else 0o444)
        subprocess.run([sys.executable, '-I', '-B', '-S', ROOT / 'tests/runtime_smoke.py'],
                       cwd=stage, env={'HOME': str(tmp), 'PATH': str(tmp / 'empty')}, check=True, timeout=30)
    finally:
        for path in paths:
            if path.is_dir():
                path.chmod(0o755)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path, nargs='?', help='new .tar.gz path, omit for a smoke test')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--rehearsal', action='store_true', help='ad hoc macOS worker signing, offline')
    mode.add_argument('--identity', metavar='SHA1', help='Developer ID Application certificate fingerprint')
    parser.add_argument('--team-id', help='Apple team ID required with --identity')
    args = parser.parse_args()
    if (args.identity is None) != (args.team_id is None):
        parser.error('supply --identity and --team-id together')
    if not (ROOT / 'Cargo.toml').is_file():
        parser.error('build the runtime from a source checkout')
    signing = None
    if args.rehearsal or args.identity is not None:
        if sys.platform != 'darwin':
            parser.error('worker signing requires macOS')
        signing = dict(identity=args.identity, team_id=args.team_id)
    if os.name != 'posix':
        parser.error('runtime packaging currently targets macOS and Linux')
    with TemporaryDirectory() as directory:
        tmp = Path(directory)
        try:
            files = contents(tmp, signing=signing)
        except ValueError as exc:
            parser.error(str(exc))
        if signing is not None:
            print('Worker signing rehearsal (ad hoc)' if args.rehearsal else 'Developer ID worker verified')
        artifact = pack(files)
        verify(tmp, artifact, files)
    if args.output:
        with args.output.open('xb') as output:
            output.write(artifact)
    print(f'Runtime verified: {len(files)} files, {len(artifact)} bytes, SHA256 {hashlib.sha256(artifact).hexdigest()}')


if __name__ == '__main__':
    main()
