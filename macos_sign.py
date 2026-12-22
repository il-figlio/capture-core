"""Build-time signing for staged macOS workers, application bundles and disk images."""
import os
from pathlib import Path
import plistlib
import re
import subprocess
import sys
from xml.parsers.expat import ExpatError

CORE_IDENTIFIER = 'com.captureonce.capture-pixels'


def _check_bundle(path, identifier):
    if path.suffix != '.app' or path.is_symlink() or not path.is_dir():
        raise ValueError('expected a regular .app directory for signing')
    for parent in path.parents:
        if parent.is_symlink() and parent not in (Path('/tmp'), Path('/var')):
            raise ValueError('unexpected link to application bundle')
    # This distribution signs a staged, self-contained tree, with no linked frameworks.
    def scan_error(error):
        raise ValueError('cannot inspect the entire application bundle') from error

    for root, directories, files in os.walk(path, onerror=scan_error):
        if any((Path(root) / name).is_symlink() for name in directories + files):
            raise ValueError('unexpected link in application bundle')
    contents = path / 'Contents'
    try:
        with (contents / 'Info.plist').open('rb') as source:
            info = plistlib.load(source)
    except (OSError, plistlib.InvalidFileException, ValueError, ExpatError) as exc:
        raise ValueError('invalid application Info.plist') from exc
    if (not isinstance(info, dict) or info.get('CFBundlePackageType') != 'APPL'
            or info.get('CFBundleIdentifier') != identifier):
        raise ValueError('unexpected application type or identifier')
    name = info.get('CFBundleExecutable')
    if not isinstance(name, str) or not name or Path(name).name != name:
        raise ValueError('expected an application executable name')
    executable = contents / 'MacOS' / name
    if not executable.is_file() or not os.access(executable, os.X_OK):
        raise ValueError('missing application executable')


def _target(path, identifier, team_id, image, bundle):
    if sys.platform != 'darwin':
        raise ValueError('macOS signing requires macOS')
    if not re.fullmatch(r'[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+', identifier):
        raise ValueError('invalid signing identifier')
    if team_id is not None and not re.fullmatch(r'[A-Z0-9]{10}', team_id):
        raise ValueError('expected a ten-character Apple team ID')
    path = Path(path).absolute()
    if image and bundle:
        raise ValueError('choose a disk image or an application bundle')
    if bundle:
        _check_bundle(path, identifier)
    elif path.is_symlink() or not path.is_file():
        raise ValueError('expected a regular file for signing')
    return path


def _codesign(*args):
    try:
        result = subprocess.run(['/usr/bin/codesign', *args], capture_output=True,
                                text=True, errors='replace', timeout=180)
    except (OSError, subprocess.TimeoutExpired):
        raise ValueError(f'codesign {args[0]} unavailable or timed out') from None
    if result.returncode:
        raise ValueError(f'codesign {args[0]} failed for {args[-1].name}')
    # codesign writes signature details to stderr.
    return result.stderr


def verify_signature(path, identifier, *, team_id=None, image=False, bundle=False):
    """Require an explicitly ad hoc signature or a timestamped Developer ID Application."""
    path = _target(path, identifier, team_id, image, bundle)
    requirement = f'identifier "{identifier}"'
    if team_id is not None:
        # Enforce the Apple signing chain and certificate types cryptographically.
        requirement += (' and anchor apple generic'
                        ' and certificate 1[field.1.2.840.113635.100.6.2.6] exists'
                        ' and certificate leaf[field.1.2.840.113635.100.6.1.13] exists'
                        f' and certificate leaf[subject.OU] = "{team_id}"')
    _codesign('--verify', '--strict', '--all-architectures', '-R=' + requirement, path)
    details = _codesign('--display', '--verbose=4', path)
    lines = details.splitlines()
    if f'Identifier={identifier}' not in lines:
        raise ValueError('unexpected signature identifier')
    if image:
        if 'Format=disk image' not in lines:
            raise ValueError('expected a signed disk image')
    else:
        kind = 'application bundle' if bundle else 'worker'
        prefix = 'Format=app bundle with Mach-O ' if bundle else 'Format=Mach-O '
        if not any(line.startswith(prefix) for line in lines):
            raise ValueError(f'expected a signed Mach-O {kind}')
        flags = re.search(r'^CodeDirectory .* flags=0x[\da-fA-F]+\(([^)]*)\)', details, re.M)
        if not flags or 'runtime' not in flags[1].split(','):
            raise ValueError(f'{kind} requires hardened runtime')
    if team_id is None:
        if 'Signature=adhoc' not in lines or 'TeamIdentifier=not set' not in lines:
            raise ValueError('expected an ad hoc rehearsal signature')
    else:
        if (f'TeamIdentifier={team_id}' not in lines or
                not any(line.startswith('Authority=Developer ID Application: ') for line in lines)):
            raise ValueError('expected Developer ID Application for the selected team')
        if not re.search(r'^Timestamp=\S', details, re.M):
            raise ValueError('Developer ID signature requires a secure timestamp')


def sign(path, identifier, *, identity=None, team_id=None, image=False, bundle=False):
    """Sign a disposable staged target in place. Omitting both credentials rehearses offline."""
    path = _target(path, identifier, team_id, image, bundle)
    if ((identity is None) != (team_id is None) or
            (identity is not None and not re.fullmatch(r'[0-9a-fA-F]{40}', identity))):
        raise ValueError('supply a SHA-1 identity fingerprint and Apple team ID together')
    options = [] if image else ['--options', 'runtime']
    _codesign('--sign', identity or '-', '--force', '--identifier', identifier,
              '--timestamp' if identity else '--timestamp=none', *options, path)
    verify_signature(path, identifier, team_id=team_id, image=image, bundle=bundle)
