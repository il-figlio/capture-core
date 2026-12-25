import copy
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
import warnings
import zipfile

import portable
from portable import verify_portable_copy

BOOK = 'bk_0123456789abcdef'


def sha(data):
    return hashlib.sha256(data).hexdigest()


class Portable(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name) / 'book'
        (self.root / 'assets').mkdir(parents=True)
        self.members = {'book.pdf': b'%PDF-1.4\nsynthetic\n%%EOF\n',
                        'assets/9.jpg': b'jpeg bytes', 'assets/9-2.tif': b'tiff bytes'}
        first, second = 'assets/9.jpg', 'assets/9-2.tif'
        self.doc = dict(format='photo-studio.portable-book', format_version=1, draft=False,
                        book=dict(id=BOOK, title='Été'), pdf='book.pdf', manifest='manifest.sha256',
                        pages=[dict(entry_id=9, asset=first, asset_sha256=sha(self.members[first]),
                                    rendition=dict(status='full')),
                               dict(entry_id=9, asset=second, asset_sha256=sha(self.members[second])),
                               dict(entry_id=88, asset=first, asset_sha256=sha(self.members[first])),
                               dict(template='blank', caption='Fin', asset=None, asset_sha256=None,
                                    rendition=dict(status='empty')),
                               dict(caption='Text only')])
        self.write()

    def write(self, raw=None):
        self.members['book.json'] = raw if raw is not None else json.dumps(self.doc).encode()
        for name, data in self.members.items():
            (self.root / name).write_bytes(data)
        manifest = ''.join(f'{sha(data)}  {name}\n' for name, data in self.members.items()).encode()
        (self.root / 'manifest.sha256').write_bytes(manifest)
        self.digest = sha(manifest)

    def archive(self, output, extra=None):
        with zipfile.ZipFile(output, 'w') as archive:
            for name in [*self.members, 'manifest.sha256']:
                with archive.open(name, 'w', force_zip64=True) as member:
                    member.write((self.root / name).read_bytes())
            if extra is not None:
                archive.writestr(extra, b'')
        return output

    def test_folder_zip_and_borrowed_stream(self):
        expected = dict(ok=True, checked=4, bad_entries=[], unexpected=[], missing=[], mismatched=[], errors=[],
                        pages=5, assets=2, book_id=BOOK, draft=False, manifest_sha256=self.digest,
                        pdf_sha256=sha(self.members['book.pdf']))
        self.assertEqual(verify_portable_copy(self.root, expected_book_id=BOOK), expected)
        path = self.archive(self.root.with_suffix('.zip'), extra='assets/')
        self.assertEqual(verify_portable_copy(path, expected_manifest_sha256=self.digest.upper()), expected)
        with tempfile.TemporaryFile() as temp:
            self.archive(temp)
            end = temp.tell()
            self.assertEqual(verify_portable_copy(temp), expected)
            self.assertEqual(temp.tell(), end)
            temp.seek(3)
            self.assertFalse(verify_portable_copy(temp, expected_book_id='bk_' + '1' * 16)['ok'])
            self.assertEqual(temp.tell(), 3)
            self.assertEqual(temp.read(1), b'\x04')

    def test_blank_draft_and_legacy(self):
        self.doc.update(draft=True, book=dict(id=None))
        self.doc['pages'][0]['rendition']['status'] = 'preview'
        self.doc['pages'].append(dict(entry_id=7, rendition=dict(status='placeholder')))
        self.write()
        report = verify_portable_copy(self.root)
        self.assertTrue(report['ok'], report)
        self.assertIsNone(report['book_id'])
        self.assertTrue(report['draft'])
        self.assertFalse(verify_portable_copy(self.root, expected_book_id=BOOK)['ok'])
        self.doc['pages'] = self.doc['pages'][3:5]
        self.doc['draft'] = False
        for name in ['assets/9.jpg', 'assets/9-2.tif']:
            del self.members[name]
            (self.root / name).unlink()
        self.write()
        self.assertEqual(verify_portable_copy(self.root)['assets'], 0)

    def test_receipt_and_cli_exit_status(self):
        previous = self.digest
        self.members['book.pdf'] += b'changed'
        self.write()
        for digest, code in [(self.digest, 0), (previous, 1), ('not hex', 1)]:
            cmd = [sys.executable, '-B', portable.__file__, str(self.root), '--manifest-sha256', digest]
            proc = subprocess.run(cmd, capture_output=True)
            self.assertEqual(proc.returncode, code, proc)
            self.assertEqual(json.loads(proc.stdout)['ok'], code == 0)

    def test_diagnostics_and_unsafe_names(self):
        asset = self.root / 'assets/9.jpg'
        asset.write_bytes(b'changed')
        self.assertEqual(verify_portable_copy(self.root)['mismatched'], ['assets/9.jpg'])
        asset.rename(self.root / 'assets/extra.jpg')
        report = verify_portable_copy(self.root)
        self.assertEqual(report['missing'], ['assets/9.jpg'])
        self.assertEqual(report['unexpected'], ['assets/extra.jpg'])
        bad_line = '0' * 64 + '  ../../outside'
        with (self.root / 'manifest.sha256').open('a') as manifest:
            manifest.write(bad_line + '\n' + sha(self.members['book.pdf']) + '  book.pdf\n')
        self.assertEqual(verify_portable_copy(self.root)['bad_entries'], [bad_line, 'book.pdf'])

    @unittest.skipIf(os.name == 'nt', 'Windows may require permission to create links')
    def test_links_and_special_files(self):
        asset_dir = self.root / 'assets'
        moved = asset_dir.rename(self.root.parent / 'moved')
        asset_dir.symlink_to(moved, target_is_directory=True)
        self.assertIn('assets', verify_portable_copy(self.root)['bad_entries'])
        asset_dir.unlink()
        moved.rename(asset_dir)
        pdf = self.root / 'book.pdf'
        moved = pdf.rename(self.root.parent / 'elsewhere')
        pdf.symlink_to(moved)
        self.assertEqual(verify_portable_copy(self.root)['bad_entries'], ['book.pdf'])
        pdf.unlink()
        os.mkfifo(pdf)
        self.assertEqual(verify_portable_copy(self.root)['bad_entries'], ['book.pdf'])

    def test_rehashed_wrong_shape_or_page_links(self):
        original = copy.deepcopy(self.doc)
        for change in [dict(draft=None), dict(draft=0), dict(format_version=True), dict(format='wrong'),
                       dict(book=dict(id=42)), dict(book=dict(id='invalid')), dict(pages=[[]]), dict(pages=[]),
                       dict(manifest='elsewhere'), dict(pdf='other.pdf'), dict(extra='/Volumes/passport')]:
            with self.subTest(change=change):
                self.doc = dict(original, **change)
                self.write()
                self.assertFalse(verify_portable_copy(self.root)['ok'])
        for change in [dict(asset='book.pdf', asset_sha256=sha(self.members['book.pdf'])),
                       dict(asset='assets/1.tif'), dict(asset_sha256=None), dict(asset_sha256='0' * 64),
                       dict(rendition=dict(status='preview')), dict(template='blank'),
                       dict(asset=None, asset_sha256=None, rendition=dict(status='placeholder'))]:
            with self.subTest(change=change):
                self.doc = copy.deepcopy(original)
                self.doc['pages'][0].update(change)
                self.write()
                self.assertFalse(verify_portable_copy(self.root)['ok'])
        del original['draft']
        for raw in [b'\xff', b'[]', json.dumps(original).encode(),
                    b'{"draft":true,"draft":false,' + json.dumps(original).encode()[1:]]:
            self.write(raw)
            self.assertFalse(verify_portable_copy(self.root)['ok'])

    def test_local_paths_in_values_and_keys(self):
        for text in ['/Volumes/card', '/Volumes', 'on /Volumes/card/a', '/Users/me/a.jpg', 'see /Users/me/a.jpg',
                     'path=/home/me/a.jpg', '/private/tmp/a', '~/Pictures/a', 'in "~/Pictures"', 'file:///Users/me/a',
                     'FILE://host/a', 'C:\\Users\\me', 'at d:/Photos/a.jpg', '\\\\nas\\photos',
                     'https://example.com/a then /Users/me/a', 'editor://open?path=/Users/me/a']:
            for note in (dict(note=text), {text: 1}, dict(nested=[{'deep': [text]}])):
                with self.subTest(note=note):
                    self.doc['pages'][3]['extra'] = note
                    self.write()
                    report = verify_portable_copy(self.root)
                    self.assertFalse(report['ok'])
                    self.assertIn('local file paths', report['errors'][0])

    def test_ordinary_text_and_web_urls_are_not_paths(self):
        for text in ['1/250 s at f/2.8', '~1/60', '~ 5/10', 'and/or', 'public/private/shared', 'studio/home/office',
                     'Home / private / shared', 'Books/volumes/2', 'Ratio 3:2', '10:/30', 'Profile: /none', 'Été :/',
                     'https://example.com/home/me', 'http://example.com/~me/a', 'https://example.com/Users/me?a=/home/b',
                     'https://example.com/Volumes/3', 'assets/9.jpg', 'My file: a', 'line\\nbreak', '\\o/']:
            for note in (dict(note=text), {text: 1}):
                with self.subTest(note=note):
                    self.doc['pages'][3]['extra'] = note
                    self.write()
                    self.assertEqual(verify_portable_copy(self.root)['errors'], [])

    def test_rehashed_nonfinite_page_metadata_is_invalid(self):
        self.doc['pages'][0]['position'] = 'coordinate'
        raw = json.dumps(self.doc).encode()
        for value in (b'NaN', b'Infinity', b'-Infinity', b'1e999'):
            with self.subTest(value=value):
                self.write(raw.replace(b'"coordinate"', value))
                stream = self.archive(io.BytesIO())
                report = verify_portable_copy(stream, expected_manifest_sha256=self.digest)
                self.assertFalse(report['ok'])
                self.assertIn('finite numbers', report['errors'][0])

    def test_archive_links_duplicate_unsafe_and_corrupt_members(self):
        link = zipfile.ZipInfo('assets/8.tif')
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        with warnings.catch_warnings():
            warnings.simplefilter('ignore', UserWarning)
            for extra in [link, 'book.pdf', 'assets/../other.jpg', 'assets/1.exe', 'assets/8.jpg', '/abs']:
                with self.subTest(extra=extra):
                    stream = self.archive(io.BytesIO(), extra)
                    self.assertFalse(verify_portable_copy(stream)['ok'])
        damaged = self.archive(io.BytesIO()).getvalue().replace(b'jpeg bytes', b'junk bytes')
        self.assertFalse(verify_portable_copy(io.BytesIO(damaged))['ok'])
        self.assertFalse(verify_portable_copy(io.BytesIO(b'no archive'))['ok'])

    def test_metadata_limits_and_streamed_assets(self):
        for key in ['_MAX_MANIFEST', '_MAX_JSON']:
            with patch.object(portable, key, 4):
                self.assertFalse(verify_portable_copy(self.root)['ok'])
        self.members['assets/9-2.tif'] = b't' * (2 * portable._CHUNK + 17)
        self.doc['pages'][1]['asset_sha256'] = sha(self.members['assets/9-2.tif'])
        self.write()
        stream = self.archive(io.BytesIO())
        read = zipfile.ZipExtFile.read

        def bounded(source, size=-1):
            if source.name.endswith(('.pdf', '.jpg', '.tif')):
                self.assertTrue(0 < size <= portable._CHUNK)
            return read(source, size)

        with patch.object(zipfile.ZipExtFile, 'read', bounded):
            self.assertTrue(verify_portable_copy(stream)['ok'])
