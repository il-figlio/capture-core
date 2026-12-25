"""Check a Capture Once Portable Copy offline, without extracting or decoding media.

A trusted manifest digest binds the report to a particular export. Without one
this checks internal consistency only. PDF layout and image quality are outside
the scope of a manifest check.
"""
import argparse
import errno
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import struct
import zipfile

MANIFEST = 'manifest.sha256'
_ASSET = re.compile(r'assets/[0-9]+(?:-[0-9]+)?\.(?:jpg|tif)')
_SHA = re.compile(r'[0-9a-f]{64}')
_BOOK = re.compile(r'bk_[0-9a-f]{16}')
_WEB_URL = re.compile(r'\bhttps?://[^\s<>"\']+', re.I)
# Match rooted paths only, so shutter speeds, "public/private/shared" and similar text stay valid.
_LOCAL_PATH = re.compile(
    r'^/Volumes|/Volumes/|(?<![\w.~-])/(?:Users|home|private)/|(?<![\w/])~/\S|\b(?i:file):[/\\]'
    r'|(?<!\w)[A-Za-z]:[\\/]\S|(?<!\\)\\\\[\w.-]+\\\w')
_CHUNK = 1 << 20
_MAX_JSON = 16 << 20
_MAX_MANIFEST = 1 << 20


def _kind(path):
    info = path.lstat()
    # Windows directory junctions can appear to be ordinary directories.
    if getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        return stat.S_IFLNK
    if stat.S_ISREG(info.st_mode) and info.st_nlink != 1:
        return stat.S_IFLNK
    return stat.S_IFMT(info.st_mode)


def _files(root, bad):
    """Walk only the two exported levels. Never enumerate a linked directory."""
    files, folders = set(), [root]
    while folders:
        for child in sorted(folders.pop().iterdir()):
            rel = child.relative_to(root).as_posix()
            kind = _kind(child)
            if rel == 'assets' and kind == stat.S_IFDIR:
                folders.append(child)
            elif kind == stat.S_IFREG:
                files.add(rel)
            else:
                bad.append(rel)
    return files


def _zip_files(archive, bad):
    files, seen = set(), set()
    for member in archive.infolist():
        name = member.orig_filename
        kind = stat.S_IFMT(member.external_attr >> 16)
        directory = name == 'assets/' and not member.file_size
        if (name != member.filename or name in seen or member.flag_bits & 1
                or member.compress_type != zipfile.ZIP_STORED or member.file_size != member.compress_size
                or kind not in (0, stat.S_IFDIR if directory else stat.S_IFREG)
                or not directory and (member.is_dir() or member.external_attr & 0x10)):
            bad.append(name)
        elif not directory:
            files.add(name)
        seen.add(name)
    return files


def _bounded(open_member, name, limit):
    with open_member(name) as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f'{name} exceeds metadata size limit')
    return data


def _digest(open_member, name):
    digest = hashlib.sha256()
    with open_member(name) as stream:
        for chunk in iter(lambda: stream.read(_CHUNK), b''):
            digest.update(chunk)
    return digest.hexdigest()


def _manifest(data, bad):
    listed = {}
    for line in data.decode('utf-8').splitlines():
        if not line.strip():
            continue
        digest, sep, rel = line.partition('  ')
        if (not sep or not _SHA.fullmatch(digest)
                or rel not in ('book.json', 'book.pdf') and not _ASSET.fullmatch(rel)):
            bad.append(line[:200])
        elif rel in listed:
            bad.append(rel)
        else:
            listed[rel] = digest
    return listed


def _unique_object(pairs):
    out = dict(pairs)
    if len(pairs) != len(out):
        raise ValueError('Duplicate field in book.json')
    return out


def _check_values(value):
    if isinstance(value, dict):
        for key, child in value.items():
            _check_values(key)
            _check_values(child)
    elif isinstance(value, list):
        for child in value:
            _check_values(child)
    elif isinstance(value, float) and not math.isfinite(value):
        raise ValueError('Expected finite numbers in book.json')
    elif isinstance(value, str) and _LOCAL_PATH.search(_WEB_URL.sub('', value)):
        raise ValueError('Portable Copy must not reference local file paths')


def _document(data, listed, expected_book_id):
    doc = json.loads(data.decode('utf-8'), object_pairs_hook=_unique_object)
    _check_values(doc)
    if (not isinstance(doc, dict) or doc.get('format') != 'photo-studio.portable-book'
            or type(doc.get('format_version')) is not int or doc['format_version'] != 1
            or not isinstance(doc.get('book'), dict) or not isinstance(doc.get('pages'), list)
            or doc.get('pdf', 'book.pdf') != 'book.pdf' or doc.get('manifest', MANIFEST) != MANIFEST):
        raise ValueError('Expected a version 1 portable book')
    draft = doc.get('draft')
    if not isinstance(draft, bool):
        raise ValueError('Expected a boolean draft flag')
    book_id = doc['book'].get('id')
    if book_id is not None and (not isinstance(book_id, str) or not _BOOK.fullmatch(book_id)):
        raise ValueError('Invalid book ID')
    if expected_book_id is not None and expected_book_id != book_id:
        raise ValueError('Book ID does not match')
    referenced = set()
    for page in doc['pages']:
        if not isinstance(page, dict):
            raise ValueError('Expected a page object')
        name, sha = page.get('asset'), page.get('asset_sha256')
        rendition = page.get('rendition', {})
        if not isinstance(rendition, dict):
            raise ValueError('Expected a rendition object')
        status = rendition.get('status')
        if name is None:
            if sha is not None or (not draft and page.get('entry_id') is not None):
                raise ValueError('Missing page asset')
            if status not in (None, 'empty') and not (draft and status == 'placeholder'):
                raise ValueError('Invalid empty page rendition')
            continue
        if not isinstance(name, str) or not _ASSET.fullmatch(name) or name not in listed:
            raise ValueError('Page references an unlisted asset')
        if sha != listed[name]:
            raise ValueError(f'Page digest does not match {name}')
        if page.get('template') == 'blank' or (status not in (None, 'full') and not (draft and status == 'preview')):
            raise ValueError('Invalid photo rendition')
        referenced.add(name)
    if referenced != listed.keys() - {'book.json', 'book.pdf'}:
        raise ValueError('Unreferenced asset in manifest')
    return dict(book_id=book_id, draft=draft, pages=len(doc['pages']), assets=len(referenced))


def _verify(result, files, open_member, expected_manifest_sha256, expected_book_id, *, member_order=None):
    if MANIFEST not in files or MANIFEST in result['bad_entries']:
        raise ValueError('Expected a regular bundle directory and manifest')
    manifest = _bounded(open_member, MANIFEST, _MAX_MANIFEST)
    fingerprint = hashlib.sha256(manifest).hexdigest()
    if expected_manifest_sha256 is not None and (
            not isinstance(expected_manifest_sha256, str) or expected_manifest_sha256.lower() != fingerprint):
        raise ValueError('Manifest SHA-256 does not match')
    invalid = set(result['bad_entries'])
    listed = _manifest(manifest, result['bad_entries'])
    result['unexpected'] = sorted(files - listed.keys() - {MANIFEST})
    # Read stored ZIP members in physical order even when the manifest is sorted differently.
    names = member_order(listed) if member_order else listed
    for name in names:
        digest = listed[name]
        if name in invalid:
            continue
        if name not in files:
            result['missing'].append(name)
            continue
        if name == 'book.json':
            document = _bounded(open_member, name, _MAX_JSON)
            actual = hashlib.sha256(document).hexdigest()
        else:
            actual = _digest(open_member, name)
        result['checked'] += 1
        if actual != digest:
            result['mismatched'].append(name)
    if any(result[k] for k in ('missing', 'mismatched', 'unexpected', 'bad_entries')):
        return
    if not {'book.json', 'book.pdf'} <= listed.keys():
        raise ValueError('Expected book.json and book.pdf in the manifest')
    try:
        summary = _document(document, listed, expected_book_id)
    except ValueError as exc:
        raise ValueError(f'book.json invalid: {exc}') from exc
    result.update(ok=True, manifest_sha256=fingerprint, pdf_sha256=listed['book.pdf'], **summary)


class _DownloadReader:
    """Hash on-disk ZIP bytes as zipfile checks members, including headers and gaps exactly once."""
    def __init__(self, stream):
        self.stream = stream
        self.tell = stream.tell
        self.seekable = stream.seekable
        self.scanning = False
        self.digest = hashlib.sha256()
        self.offset = 0
        self.error = None

    def seek(self, *args):
        try:
            return self.stream.seek(*args)
        except OSError as exc:
            # A ZIP64 probe may legitimately seek before the beginning of a short file.
            if exc.errno != errno.EINVAL:
                self.error = exc
            raise

    def read(self, size=-1):
        try:
            if not self.scanning:
                return self.stream.read(size)
            position = self.tell()
            # Python 3.13 can seek over ZIP64 extras instead of reading them.
            self.advance(position)
            block = self.stream.read(size)
        except OSError as exc:
            # zipfile translates some local read failures into BadZipFile.
            self.error = exc
            raise
        if position == self.offset:
            self.digest.update(block)
            self.offset += len(block)
        return block

    def advance(self, end):
        if self.offset < end:
            self.seek(self.offset)
            while self.offset < end:
                block = self.stream.read(min(_CHUNK, end - self.offset))
                if not block:
                    break
                self.digest.update(block)
                self.offset += len(block)


def verify_portable_copy(path, *, expected_manifest_sha256=None, expected_book_id=None):
    """Check a directory, stored ZIP path or borrowed seekable binary ZIP stream."""
    result = dict(ok=False, checked=0, mismatched=[], missing=[], unexpected=[], bad_entries=[], errors=[])
    try:
        if isinstance(path, (str, os.PathLike)):
            path = Path(path)
            kind = _kind(path)
            if kind == stat.S_IFDIR:
                files = _files(path, result['bad_entries'])
                _verify(result, files, lambda name: (path / name).open('rb'),
                        expected_manifest_sha256, expected_book_id)
                return result
            if kind != stat.S_IFREG:
                raise ValueError('Expected a regular bundle directory or ZIP')
            position = None
        elif hasattr(path, 'read') and hasattr(path, 'seek') and hasattr(path, 'tell'):
            position = path.tell()
        else:
            raise ValueError('Expected a path or seekable binary ZIP stream')
        try:
            with zipfile.ZipFile(path) as archive:
                files = _zip_files(archive, result['bad_entries'])

                def file_order(names):
                    offsets = {info.filename: info.header_offset for info in archive.infolist()}
                    path.scanning = True  # Skip initial directory and manifest probes.
                    return sorted(names, key=lambda name: offsets.get(name, -1))

                _verify(result, files, archive.open, expected_manifest_sha256, expected_book_id,
                        member_order=file_order if isinstance(path, _DownloadReader) else None)
        finally:
            if position is not None:
                path.seek(position)
    except (OSError, TypeError, ValueError, RuntimeError, OverflowError, EOFError, struct.error, zipfile.BadZipFile) as exc:
        if isinstance(path, _DownloadReader) and isinstance(exc, OSError):
            raise
        result['errors'].append(str(exc) if isinstance(exc, ValueError) else type(exc).__name__)
    return result


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('path')
    cli.add_argument('--manifest-sha256', metavar='HEX')
    args = cli.parse_args()
    result = verify_portable_copy(args.path, expected_manifest_sha256=args.manifest_sha256)
    print(json.dumps(result, sort_keys=True))
    return 0 if result['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
