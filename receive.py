"""Receive a Portable Copy through a caller-supplied stream on macOS or Linux."""
from contextlib import contextmanager
import errno
import os
from pathlib import Path
import re
import stat

if __package__:
    from .portable import _DownloadReader, verify_portable_copy
else:
    from portable import _DownloadReader, verify_portable_copy

_CHUNK = 1 << 20
_SHA = r'[a-f0-9]{64}'
_PART = re.compile(fr'({_SHA})-({_SHA})-([1-9][0-9]{{0,18}})\.part')

# macOS reports ENOTSUP for a hard link on exFAT or FAT. Linux reports EPERM.
_NO_LINKS = {errno.ENOTSUP, errno.EOPNOTSUPP, errno.EPERM, errno.ENOSYS}


def _move_new(source, destination, *, source_dir=None, destination_dir=None):
    """Give a finished, synced file a new name. Never replace an existing destination."""
    try:
        if source_dir is None:
            os.link(source, destination)
        else:
            os.link(source, destination, src_dir_fd=source_dir, dst_dir_fd=destination_dir, follow_symlinks=False)
    except OSError as exc:
        if exc.errno not in _NO_LINKS:
            raise
    else:
        os.unlink(source, dir_fd=source_dir)
        return

    # exFAT also lacks an exclusive rename. Reserve the name with an empty file,
    # then move the finished file over that reservation only. A crash in between
    # leaves an empty file, never part of a copy.
    held = os.open(destination, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600, dir_fd=destination_dir)

    def reserved():
        try:
            info = os.stat(destination, dir_fd=destination_dir, follow_symlinks=False)
        except FileNotFoundError:
            return False
        return info.st_size == 0 and os.path.samestat(info, os.fstat(held))

    try:
        if not reserved():
            raise FileExistsError(errno.EEXIST, 'Another program wrote the destination', str(destination))
        try:
            os.rename(source, destination, src_dir_fd=source_dir, dst_dir_fd=destination_dir)
        except BaseException:
            if reserved():
                os.unlink(destination, dir_fd=destination_dir)
            raise
    finally:
        os.close(held)


def _headers(response, manifest, offset, etag, total):
    fields = {}
    for key, value in response.headers.items():
        key = key.lower()
        if key in ('x-manifest-sha256', 'etag', 'content-range', 'content-length', 'content-encoding', 'content-type'):
            if key in fields or not isinstance(value, str):
                raise ValueError(f'Invalid {key} header')
            fields[key] = value.strip()
    if response.status not in (200, 206):
        raise ValueError(f'Book download returned HTTP {response.status}')
    if fields.get('x-manifest-sha256') != manifest:
        raise ValueError('Unexpected manifest SHA-256')
    if (fields.get('content-encoding', 'identity').lower() != 'identity' or
            fields.get('content-type', 'application/zip').split(';')[0].strip().lower() != 'application/zip'):
        raise ValueError('Expected original ZIP bytes')
    tag = fields.get('etag', '')
    length = fields.get('content-length', '')
    if not re.fullmatch(f'"{_SHA}"', tag) or not re.fullmatch('[1-9][0-9]{0,18}', length):
        raise ValueError('Expected a strong ZIP SHA-256 ETag and a positive Content-Length')
    if response.status == 200:
        if 'content-range' in fields:
            raise ValueError('Unexpected Content-Range on a complete response')
        return 0, tag, int(length)
    if (not offset or etag != tag or int(length) != total - offset or
            fields.get('content-range') != f'bytes {offset}-{total - 1}/{total}'):
        raise ValueError('Partial response does not match the interrupted copy')
    return offset, tag, total


@contextmanager
def _workspace(destination):
    import fcntl
    flags = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY
    name = '.' + destination.name + '.capture-part'
    parent = os.open(destination.parent, flags)
    try:
        try:
            existing = os.stat(destination.name, dir_fd=parent, follow_symlinks=False)
        except FileNotFoundError:
            existing = None
        if existing:
            # A process can die between link() and unlink(). Only the exact
            # recorded two-name inode may be finalized by another invocation.
            if not stat.S_ISREG(existing.st_mode) or existing.st_nlink != 2:
                raise FileExistsError(destination)
            try:
                stage = os.open(name, flags, dir_fd=parent)
            except FileNotFoundError:
                raise FileExistsError(destination) from None
        else:
            try:
                os.mkdir(name, 0o700, dir_fd=parent)
            except FileExistsError:
                pass
            stage = os.open(name, flags, dir_fd=parent)
        try:
            info = os.fstat(stage)
            if info.st_uid != os.geteuid() or info.st_mode & 0o077:
                raise ValueError('Expected a private transfer directory')
            fcntl.flock(stage, fcntl.LOCK_EX | fcntl.LOCK_NB)
            yield parent, stage, existing
            os.rmdir(name, dir_fd=parent)
        finally:
            os.close(stage)
    finally:
        os.close(parent)


def _payload(stage, name, create=False, existing=None):
    flags = os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK
    if create:
        flags |= os.O_CREAT | os.O_EXCL
    stream = os.fdopen(os.open(name, flags, 0o600, dir_fd=stage), 'r+b')
    info = os.fstat(stream.fileno())
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
            or info.st_mode & 0o077 or info.st_nlink != (2 if existing else 1)
            or (existing and not os.path.samestat(existing, info))):
        stream.close()
        raise ValueError('Expected a private regular partial file')
    return stream


def _partial(stage, manifest, existing):
    # A single filename binds length, ETag and expected manifest. No sidecar
    # can get ahead of the actual bytes written during a crash.
    # macOS keeps extended attributes in ._ companions on exFAT.
    names = [name for name in os.listdir(stage) if not name.startswith('._')]
    if not names:
        if existing:
            raise FileExistsError('Destination already exists')
        return None, 0, None, None
    match = _PART.fullmatch(names[0])
    if len(names) != 1 or not match or match[1] != manifest:
        raise ValueError('Unrecognized transfer directory or different manifest')
    total = int(match[3])
    with _payload(stage, names[0], existing=existing) as stream:
        offset = os.fstat(stream.fileno()).st_size
    if offset > total or (existing and offset != total):
        raise ValueError('Partial file has an invalid length')
    return names[0], offset, f'"{match[2]}"', total


def _copy(stream, response, remaining):
    while remaining:
        amount = min(remaining, _CHUNK)
        block = response.read(amount)
        if not block:
            raise EOFError('Interrupted book download. Retry the same destination.')
        if len(block) > amount:
            raise ValueError('Response exceeded requested chunk size')
        stream.write(block)
        remaining -= len(block)
    stream.flush()
    os.fsync(stream.fileno())


def receive_portable(destination, expected_manifest_sha256, fetch, *, expected_book_id=None):
    """Save a new verified ZIP, or resume an interrupted download to the same path.

    fetch(offset, etag) returns a context manager for an HTTP-like response.
    At offset zero, issue a normal GET. Otherwise send Range: bytes={offset}-
    and the quoted ETag as If-Range. No network or credentials are handled here.
    Returns a verification report with bytes, etag and resumed_from. A transport
    error leaves the private partial for another call. A bad complete copy is
    rejected and discarded. A verified copy with a different book ID is kept,
    so a corrected ID can finish without another download. Use an existing
    writable, trusted local directory.
    """
    destination = Path(destination)
    if os.name != 'posix':
        raise OSError('Receiving requires macOS or Linux')
    if not isinstance(expected_manifest_sha256, str) or not re.fullmatch(_SHA, expected_manifest_sha256.lower()):
        raise ValueError('Expected a trusted manifest SHA-256')
    manifest = expected_manifest_sha256.lower()
    with _workspace(destination) as (parent, stage, existing):
        name, offset, etag, total = _partial(stage, manifest, existing)
        if offset != total:
            with fetch(offset, etag if offset else None) as response:
                offset, etag, total = _headers(response, manifest, offset, etag, total)
                if not offset:
                    # If-Range can return a replacement representation. Validate
                    # the full response headers before retiring the old prefix.
                    if name:
                        os.unlink(name, dir_fd=stage)
                    name = f'{manifest}-{etag[1:-1]}-{total}.part'
                with _payload(stage, name, create=not offset) as stream:
                    if stream.seek(0, os.SEEK_END) != offset:
                        raise ValueError('Partial file changed during download')
                    _copy(stream, response, total - offset)

        # A crash after the last write can finish locally without another GET.
        with _payload(stage, name, existing=existing) as stream:
            # A complete partial can also mean the last fsync failed. Retry it
            # even for offline recovery, before verifying or publishing bytes.
            if offset == total:
                os.fsync(stream.fileno())
            before = os.fstat(stream.fileno())
            reader = _DownloadReader(stream)
            report = verify_portable_copy(reader, expected_manifest_sha256=manifest)
            if reader.error:
                raise reader.error
            reader.advance(total)
            after = os.fstat(stream.fileno())
            if (before.st_mtime_ns, before.st_size) != (after.st_mtime_ns, after.st_size):
                raise ValueError('Partial file changed during verification')
            if reader.offset != total or after.st_size != total or reader.digest.hexdigest() != etag[1:-1]:
                os.unlink(name, dir_fd=stage)
                raise ValueError('Downloaded ZIP does not match its ETag. Retry the download.')
            if not report['ok']:
                os.unlink(name, dir_fd=stage)
                raise ValueError('Portable Copy failed verification against the expected receipt')
            if expected_book_id is not None and report['book_id'] != expected_book_id:
                raise ValueError('Book ID does not match. The verified download was kept for a corrected retry.')
            # No-replace publication, including if a competing writer won during verification.
            if not os.path.samestat(os.fstat(stream.fileno()), os.stat(name, dir_fd=stage, follow_symlinks=False)):
                raise ValueError('Partial file was replaced')
            if existing:
                os.unlink(name, dir_fd=stage)
            else:
                _move_new(name, destination.name, source_dir=stage, destination_dir=parent)
        return dict(report, bytes=total, etag=etag, resumed_from=offset)
