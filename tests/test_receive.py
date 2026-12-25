"""Transfer synthetic portable copies via a caller-provided response."""
from email.message import Message
import errno
import hashlib
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from receive import receive_portable

BOOK = 'bk_0123456789abcdef'


def sha(data):
    return hashlib.sha256(data).hexdigest()


def fixture():
    asset = b'photo' * 430000
    page = dict(entry_id=9, asset='assets/9.jpg', asset_sha256=sha(asset), rendition=dict(status='full'))
    doc = dict(format='photo-studio.portable-book', format_version=1, draft=False,
               book=dict(id=BOOK), pages=[page])
    files = {'book.json': json.dumps(doc).encode(), 'book.pdf': b'%PDF-1.4 sample', page['asset']: asset}
    manifest = ''.join(f'{sha(data)}  {name}\n' for name, data in files.items()).encode()
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, 'w') as archive:
        for name, data in files.items():
            archive.writestr(name, data)
        archive.writestr('manifest.sha256', manifest)
    return stream.getvalue(), sha(manifest)


class Response(io.BytesIO):
    def __init__(self, data, manifest, offset=0):
        super().__init__(data[offset:])
        self.status = 206 if offset else 200
        self.headers = Message()
        self.headers['ETag'] = f'"{sha(data)}"'
        self.headers['Content-Length'] = str(len(data) - offset)
        self.headers['X-Manifest-SHA256'] = manifest
        if offset:
            self.headers['Content-Range'] = f'bytes {offset}-{len(data)-1}/{len(data)}'

    def read(self, n=-1):
        if not 0 < n <= 1 << 20:
            raise AssertionError('unbounded read')
        return super().read(n)


@unittest.skipUnless(os.name == 'posix', 'receiver supports macOS and Linux')
class Receive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data, cls.digest = fixture()
        cls.tag = f'"{sha(cls.data)}"'

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dest = Path(tmp.name) / 'Proof 1.zip'
        self.stage = self.dest.parent / '.Proof 1.zip.capture-part'
        self.calls = []

    def run_transfer(self, response, digest=None, book_id=BOOK):
        def fetch(offset, etag):
            self.calls.append((offset, etag))
            self.assertFalse(self.dest.exists())
            self.assertEqual(stat.S_IMODE(self.stage.stat().st_mode), 0o700)
            self.assertIsNotNone(response, 'unexpected fetch')
            return response

        return receive_portable(self.dest, self.digest if digest is None else digest, fetch, expected_book_id=book_id)

    def interrupt(self, size=8193):
        data = Response(self.data, self.digest)
        data.truncate(size)
        with self.assertRaises(EOFError):
            self.run_transfer(data)
        self.assertTrue(data.closed)
        self.assertFalse(self.dest.exists())
        partial, = self.stage.iterdir()
        self.assertEqual(partial.read_bytes(), self.data[:size])
        self.assertEqual(stat.S_IMODE(partial.stat().st_mode), 0o600)
        return partial

    def test_interruption_and_verified_resume(self):
        self.interrupt()
        result = self.run_transfer(Response(self.data, self.digest, 8193), self.digest.upper())
        self.assertEqual(self.calls, [(0, None), (8193, self.tag)])
        self.assertEqual(result['resumed_from'], 8193)
        self.assertEqual(result['etag'], self.tag)
        self.assertEqual(result['bytes'], len(self.data))
        self.assertEqual(result['manifest_sha256'], self.digest)
        self.assertEqual((result['ok'], result['book_id'], result['pages']), (True, BOOK, 1))
        self.assertEqual(self.dest.read_bytes(), self.data)
        self.assertEqual(stat.S_IMODE(self.dest.stat().st_mode), 0o600)
        self.assertFalse(self.stage.exists())
        with self.assertRaises(FileExistsError):
            self.run_transfer(None)

    def test_broken_connection_and_server_restart(self):
        response = Response(self.data, self.digest)
        response.read = unittest.mock.Mock(side_effect=[self.data[:123], ConnectionResetError()])
        with self.assertRaises(ConnectionResetError):
            self.run_transfer(response)
        other = io.BytesIO(self.data)
        with zipfile.ZipFile(other, 'a') as archive:
            archive.comment = b'New representation of the same book'
        report = self.run_transfer(Response(other.getvalue(), self.digest))
        self.assertEqual(self.calls[-1], (123, self.tag))
        self.assertEqual(report['resumed_from'], 0)
        self.assertEqual(self.dest.read_bytes(), other.getvalue())

    def test_invalid_headers_never_discard_prefix(self):
        part = self.interrupt()
        for header, value in [('ETag', 'W/' + self.tag), ('etag', '"' + '1' * 64 + '"'),
                              ('X-Manifest-SHA256', None), ('x-manifest-sha256', '1' * 64),
                              ('Content-Length', '1'), ('Content-Length', 'x'), ('Content-Encoding', 'gzip'),
                              ('Content-Range', None), ('Content-Range', 'bytes 8194-12000/12001')]:
            with self.subTest(header=header, value=value):
                resp = Response(self.data, self.digest, 8193)
                del resp.headers[header]
                if value is not None:
                    resp.headers[header] = value
                with self.assertRaises(ValueError):
                    self.run_transfer(resp)
                self.assertEqual(part.read_bytes(), self.data[:8193])
        full = Response(self.data, self.digest)
        full.headers['ETag'] = self.tag
        busy = Response(self.data, self.digest)
        busy.status = 503
        for response in (full, busy, Response(self.data, '0' * 64)):
            with self.assertRaises(ValueError):
                self.run_transfer(response)
            self.assertEqual(part.read_bytes(), self.data[:8193])
        with self.assertRaises(ValueError):
            self.run_transfer(None, '0' * 64)
        self.assertFalse(self.dest.exists())

    def test_rejects_wrong_receipt_changed_zip_and_partial(self):
        for digest in ('', '0' * 63, b'0' * 64, 'g' * 64):
            with self.assertRaises(ValueError):
                self.run_transfer(None, digest)
        self.assertFalse(self.stage.exists())
        with self.assertRaises(ValueError):
            self.run_transfer(Response(self.data, '0' * 64), '0' * 64)
        with self.assertRaises(ValueError):
            self.run_transfer(Response(b'not a zip', self.digest))
        part = self.interrupt()
        part.write_bytes(b'?' * 8193)
        with self.assertRaisesRegex(ValueError, 'ETag'):
            self.run_transfer(Response(self.data, self.digest, 8193))
        self.assertFalse(self.dest.exists())
        self.assertFalse(part.exists())
        self.assertTrue(self.run_transfer(Response(self.data, self.digest))['ok'])

    def test_wrong_book_id_keeps_verified_download(self):
        for response in (Response(self.data, self.digest), None):
            with self.assertRaisesRegex(ValueError, 'Book ID'):
                self.run_transfer(response, book_id='bk_' + '0' * 16)
            self.assertFalse(self.dest.exists())
        self.assertEqual(self.run_transfer(None)['resumed_from'], len(self.data))
        self.assertEqual(self.calls, [(0, None)])
        self.assertEqual(self.dest.read_bytes(), self.data)

    def test_publishes_without_hard_links(self):
        for code in (errno.ENOTSUP, errno.EPERM):
            with self.subTest(code=code), patch.object(os, 'link', side_effect=OSError(code, 'no links')):
                self.assertTrue(self.run_transfer(Response(self.data, self.digest))['ok'])
                self.assertEqual(self.dest.read_bytes(), self.data)
                self.assertEqual(list(self.dest.parent.iterdir()), [self.dest])
                with self.assertRaises(FileExistsError):
                    self.run_transfer(None)
                self.dest.unlink()

    def test_no_hard_links_never_replaces_or_leaves_a_partial(self):
        unsupported = OSError(errno.ENOTSUP, 'no links')

        def write_first(*args, **kwargs):
            self.dest.write_bytes(b'new')
            raise unsupported

        reserve = os.open

        def write_after_reservation(path, flags, *args, **kwargs):
            fd = reserve(path, flags, *args, **kwargs)
            if path == self.dest.name and flags & os.O_EXCL:
                self.dest.write_bytes(b'new')
            return fd

        with patch.object(os, 'link', write_first), self.assertRaises(FileExistsError):
            self.run_transfer(Response(self.data, self.digest))
        self.assertEqual(self.dest.read_bytes(), b'new')
        self.dest.unlink()
        with patch.object(os, 'link', side_effect=unsupported):
            with patch.object(os, 'open', write_after_reservation), self.assertRaises(FileExistsError):
                self.run_transfer(None)
            self.assertEqual(self.dest.read_bytes(), b'new')
            self.dest.unlink()
            with patch.object(os, 'rename', side_effect=OSError(errno.EIO, 'failed')), self.assertRaises(OSError):
                self.run_transfer(None)
            self.assertFalse(self.dest.exists())
            self.assertTrue(self.run_transfer(None)['ok'])
        self.assertEqual(self.calls, [(0, None)])
        self.assertEqual(self.dest.read_bytes(), self.data)

    def test_ignores_macos_attribute_companions_when_resuming(self):
        part = self.interrupt()
        companion = part.with_name('._' + part.name)
        companion.write_bytes(b'attributes')
        reads = os.listdir

        def orphan(path):
            names = reads(path)
            companion.unlink()  # exFAT removes the companion with its file.
            return names

        with patch.object(os, 'listdir', orphan):
            self.assertEqual(self.run_transfer(Response(self.data, self.digest, 8193))['resumed_from'], 8193)

    def test_complete_partial_retries_failed_flush_before_publication(self):
        with patch.object(os, 'fsync', side_effect=OSError(errno.ENOSPC, 'full')) as flush:
            for response in (Response(self.data, self.digest), None):
                with self.assertRaises(OSError) as error:
                    self.run_transfer(response)
                self.assertEqual(error.exception.errno, errno.ENOSPC)
                self.assertFalse(self.dest.exists())
                part, = self.stage.iterdir()
                self.assertEqual(part.stat().st_size, len(self.data))
            self.assertEqual(flush.call_count, 2)
        report = self.run_transfer(None)
        self.assertEqual(report['resumed_from'], len(self.data))
        self.assertEqual(self.calls, [(0, None)])

    def test_local_read_failure_retains_complete_bytes_for_offline_retry(self):
        class Unreadable(io.BufferedRandom):
            def read(self, n=-1):
                raise OSError(errno.EIO, 'temporary read error')

        with patch.object(os, 'fdopen', lambda fd, mode: Unreadable(io.FileIO(fd, mode))):
            with self.assertRaises(OSError) as error:
                self.run_transfer(Response(self.data, self.digest))
            self.assertEqual(error.exception.errno, errno.EIO)
        self.assertFalse(self.dest.exists())
        self.assertEqual(self.run_transfer(None)['resumed_from'], len(self.data))
        self.assertEqual(self.dest.read_bytes(), self.data)
        self.assertEqual(self.calls, [(0, None)])

    def test_zip64_resume_hashes_stored_payload_once_in_file_order(self):
        # Force ZIP64 directory records and data descriptors without a large allocation.
        class Pipe(io.BytesIO):
            def seek(self, *args):
                raise io.UnsupportedOperation

        serialized = Pipe()
        with zipfile.ZipFile(io.BytesIO(self.data)) as source, patch.object(zipfile, 'ZIP64_LIMIT', 64), \
                zipfile.ZipFile(serialized, 'w') as archive:
            archive.writestr('assets/', b'')
            for name in ('assets/9.jpg', 'manifest.sha256', 'book.pdf', 'book.json'):
                archive.writestr(name, source.read(name))
            archive.comment = b'ZIP64 fixture'
        data = serialized.getvalue()
        self.assertIn(b'PK\x06\x06', data)
        start = Response(data, self.digest)
        start.truncate(9917)
        with self.assertRaises(EOFError):
            self.run_transfer(start)

        class Counter(io.BufferedRandom):
            total = 0

            def read(self, n=-1):
                block = super().read(n)
                Counter.total += len(block)
                return block

        with patch.object(os, 'fdopen', lambda fd, mode: Counter(io.FileIO(fd, mode))):
            report = self.run_transfer(Response(data, self.digest, 9917))
        self.assertEqual(report['resumed_from'], 9917)
        self.assertEqual(self.dest.read_bytes(), data)
        self.assertEqual(report['etag'], '"' + sha(data) + '"')
        # Repeated directory, manifest and end-record probes are small and bounded.
        self.assertGreaterEqual(Counter.total, len(data))
        self.assertLess(Counter.total, len(data) + 96 * 1024)

    def test_hash_includes_zip_comment_even_when_all_members_match(self):
        altered = io.BytesIO(self.data)
        with zipfile.ZipFile(altered, 'a') as archive:
            archive.comment = b'checked'
        response = Response(altered.getvalue(), self.digest)
        response.seek(-1, os.SEEK_END)
        response.write(b'X')
        response.seek(0)
        with self.assertRaisesRegex(ValueError, 'ETag'):
            self.run_transfer(response)
        self.assertFalse(self.dest.exists())

    def test_publish_collision_preserves_data_and_complete_retry_is_offline(self):
        link = os.link

        def compete(*args, **kwargs):
            self.dest.write_bytes(b'new')
            link(*args, **kwargs)

        with patch.object(os, 'link', compete), self.assertRaises(FileExistsError):
            self.run_transfer(Response(self.data, self.digest))
        self.assertEqual(self.dest.read_bytes(), b'new')
        self.dest.unlink()
        self.assertEqual(self.run_transfer(None)['resumed_from'], len(self.data))
        self.assertEqual(self.dest.read_bytes(), self.data)

    def test_crash_after_publish_before_unlink_finishes_offline(self):
        source = self.dest.parent / 'source.zip'
        source.write_bytes(self.data)
        code = """
import io, os, sys
from receive import receive_portable

def fetch(offset, etag):
    with open(sys.argv[1], 'rb') as source:
        data = source.read()
    stream = io.BytesIO(data)
    stream.status = 200
    stream.headers = {'Content-Length': str(len(data)), 'ETag': sys.argv[4], 'X-Manifest-SHA256': sys.argv[3]}
    return stream

link = os.link
def crash(*args, **kwargs):
    link(*args, **kwargs)
    os._exit(77)
os.link = crash
receive_portable(sys.argv[2], sys.argv[3], fetch)
"""
        child = subprocess.run([sys.executable, '-B', '-S', '-c', code, source, self.dest, self.digest, self.tag],
                               cwd=Path(__file__).resolve().parents[1], timeout=10)
        self.assertEqual(child.returncode, 77)
        inode = self.dest.stat().st_ino
        self.assertEqual(self.dest.stat().st_nlink, 2)
        self.assertEqual(self.run_transfer(None)['resumed_from'], len(self.data))
        self.assertEqual(self.dest.stat().st_ino, inode)
        self.assertEqual(self.dest.stat().st_nlink, 1)
        self.assertFalse(self.stage.exists())
        self.assertEqual(self.dest.read_bytes(), self.data)

    def test_linked_partial_and_directory_are_refused(self):
        outside = self.dest.parent / 'original'
        outside.write_bytes(b'original')
        self.stage.symlink_to(self.dest.parent)
        with self.assertRaises(OSError):
            self.run_transfer(None)
        self.stage.unlink()
        part = self.interrupt()
        part.unlink()
        part.symlink_to(outside)
        with self.assertRaises(OSError):
            self.run_transfer(None)
        part.unlink()
        os.link(outside, part)
        with self.assertRaises(ValueError):
            self.run_transfer(None)
        self.assertEqual(outside.read_bytes(), b'original')

    def test_another_writer_cannot_append_simultaneously(self):
        def fetch(offset, etag):
            with self.assertRaises(BlockingIOError):
                self.run_transfer(None)
            return Response(self.data, self.digest)
        self.assertTrue(receive_portable(self.dest, self.digest, fetch)['ok'])
