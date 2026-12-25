import errno
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import cube
import look
import recipes

ROOT = Path(recipes.__file__).resolve().parent
LUT = ROOT / 'examples/swap-rb.cube'
PRESET = ROOT / 'examples/soft-light.json'


class RecipeAttachment(unittest.TestCase):
    def setUp(self):
        self.raw = LUT.read_bytes()
        self.table = cube.parse(self.raw)
        self.settings = dict(name='Été', profile_id='chrome', look_id=self.table.id,
                             params=dict(profile_amount=.7, tone_curve={'rgb': [[0, 0], [1, .9]]}))

    def test_matches_compiled_table_and_keeps_settings(self):
        # Titles, comments and equivalent spellings are outside the compiled table.
        alternate = b'TITLE "Studio"\n' + self.raw.replace(b'0 0 1\n', b'0e0 0.0 1.0\n')
        for amount in (None, 0, .35, 1):
            with self.subTest(amount=amount):
                if amount is not None:
                    self.settings['params']['lut_amount'] = amount
                reference = json.dumps(look.encode(self.settings)).encode()
                result = recipes.attach(reference, alternate)
                self.assertIsInstance(result, bytes)
                self.assertEqual(result, recipes.attach(reference, self.raw))
                self.assertEqual(look.parse(result), (self.settings, self.table))
                self.assertEqual(recipes.inspect(result)['id'], recipes.inspect(reference)['id'])
                self.assertFalse(recipes.inspect(result)['needs_lut'])

    def test_rejects_wrong_samples_domain_and_invalid_input(self):
        reference = json.dumps(look.encode(self.settings)).encode()
        for other in (self.raw.replace(b'1 1 1\n', b'1 1 0.99999994\n'),
                      b'DOMAIN_MIN -1 0 0\n' + self.raw):
            with self.assertRaisesRegex(ValueError, 'does not match'):
                recipes.attach(reference, other)
        with self.assertRaisesRegex(ValueError, 'Incomplete'):
            recipes.attach(reference, b'LUT_3D_SIZE 2\n')
        with self.assertRaisesRegex(ValueError, 'unique'):
            recipes.attach(b'{"name":"A","name":"B"}', self.raw)

    def test_requires_an_unresolved_table_reference(self):
        for document in (look.encode(self.settings, self.table),
                         look.encode(dict(self.settings, look_id='classic_chrome')),
                         look.encode(dict(self.settings, look_id=None))):
            with self.assertRaisesRegex(ValueError, 'reference-only'):
                recipes.attach(json.dumps(document).encode(), self.raw)


class RecipeCommands(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / 'Coast.capture.json'

    def command(self, *args, error=None):
        run = subprocess.run([sys.executable, '-I', '-B', '-S', ROOT / 'recipes.py', *args],
                             cwd=self.root, capture_output=True, timeout=10)
        self.assertNotIn(b'Traceback', run.stderr)
        if error:
            self.assertEqual(run.returncode, 2, run.stderr)
            self.assertFalse(run.stdout)
            self.assertIn(error, run.stderr.decode())
        else:
            self.assertEqual(run.returncode, 0, run.stderr)
            return json.loads(run.stdout)

    def test_reference_attach_extract_detach(self):
        record = self.command('create', self.path, '--name', 'Été', '--lut', LUT, '--preset', PRESET)
        self.assertTrue(record['needs_lut'])
        self.assertEqual(record['lut_mode'], 'reference')
        self.assertNotIn('lut', json.loads(self.path.read_bytes()))
        self.assertEqual(record['output_sha256'], hashlib.sha256(self.path.read_bytes()).hexdigest())
        self.assertEqual(record['recipe']['params'], json.loads(PRESET.read_bytes())['params'])
        valid = self.command('inspect', self.path, '--lut', LUT)
        self.assertEqual(valid, recipes.inspect(self.path.read_bytes(), lut=LUT.read_bytes()))
        self.assertFalse(valid['needs_lut'])
        self.assertEqual(valid['id'], record['id'])
        other = self.root / 'Other.cube'
        other.write_bytes(b'DOMAIN_MAX 2 2 2\n' + LUT.read_bytes())
        copy = self.root / 'Copy.capture.json'
        self.command('attach', self.path, copy, '--lut', other, error='does not match')
        self.command('inspect', self.path, '--lut', other, error='does not match')
        self.command('extract', self.path, copy, error='no embedded')
        self.assertFalse(copy.exists())
        info = self.command('attach', self.path, copy, '--lut', LUT)
        self.assertEqual(copy.read_bytes(), recipes.attach(self.path.read_bytes(), LUT.read_bytes()))
        # Existing scripts can still reattach the identical table to an embedded file.
        repeat = self.root / 'Repeated.capture.json'
        self.command('attach', copy, repeat, '--lut', LUT)
        self.assertEqual(copy.read_bytes(), repeat.read_bytes())
        self.assertEqual(info['id'], record['id'])
        self.assertNotIn('data', info['lut'])
        self.assertEqual(info['lut_mode'], 'embedded')
        self.assertEqual(self.command('inspect', copy)['lut'], valid['lut'])
        output = self.root / 'Shared.cube'
        self.command('extract', copy, output)
        self.assertEqual(cube.parse(output.read_bytes()), cube.parse(LUT.read_bytes()))
        self.assertNotIn(b'TITLE', output.read_bytes())
        again = self.root / 'Again.capture.json'
        self.command('detach', copy, again)
        self.assertEqual(again.read_bytes(), self.path.read_bytes())

    def test_lut_strength_round_trip_keeps_table_at_full_strength(self):
        create = ('create', self.path, '--name', 'Coast')
        self.command(*create, '--lut-amount', '0', error='requires --lut')
        self.command(*create, '--lut', LUT, '--lut-amount', '1.1', error='lut_amount')
        self.assertFalse(self.path.exists())
        record = self.command(*create, '--lut', LUT, '--lut-amount', '.35')
        self.assertEqual(record['recipe']['params'], {'lut_amount': .35})
        copy = self.root / 'Embedded.capture.json'
        output = self.root / 'Original.cube'
        again = self.root / 'Reference.capture.json'
        for op in (('inspect', self.path), ('attach', self.path, copy, '--lut', LUT),
                   ('inspect', copy), ('extract', copy, output), ('detach', copy, again)):
            result = self.command(*op)
            self.assertEqual(result['recipe'], record['recipe'])
            self.assertEqual(result['id'], record['id'])
        self.assertEqual(cube.parse(output.read_bytes()), cube.parse(LUT.read_bytes()))
        self.assertEqual(again.read_bytes(), self.path.read_bytes())

    def test_film_and_invalid_inputs(self):
        info = self.command('create', self.path, '--name', 'Salt', '--profile', 'chrome', '--film', 'classic_chrome')
        self.assertEqual(info['lut_mode'], 'none')
        self.assertEqual(info['recipe']['look_id'], 'classic_chrome')
        self.assertFalse(info['needs_lut'])
        saved = self.path.read_bytes()
        self.command('create', self.path, '--name', 'Replace', error='File exists')
        self.assertEqual(self.path.read_bytes(), saved)
        output = self.root / 'New.capture.json'
        self.command('create', output, '--name', 'Orphan', '--embed', error='requires --lut')
        rotation = self.root / 'preset.json'
        rotation.write_text('{"kind":"preset","version":1,"params":{"rotation":5}}')
        self.command('create', output, '--name', 'Rotate', '--preset', rotation, error='rotation')
        self.assertFalse(output.exists())
        self.path.write_bytes(b'{"name": "One", "name": "Two"}')
        self.command('inspect', self.path, error='unique')
        self.path.write_bytes(b'x' * (recipes.look.MAX_SOURCE + 1))
        self.command('inspect', self.path, error='6 MiB')

    def test_float32_roundtrip_including_nonstandard_domain(self):
        text = (b'DOMAIN_MIN -0.012345678 -1 0\nDOMAIN_MAX 1.13456789 1 0.875\n'
                b'LUT_3D_SIZE 2\n' + b'-0 1.4e-45 -12.3456789\n' * 8)
        table = cube.parse(text)
        self.assertEqual(cube.parse(recipes.cube_bytes(table)).blob, table.blob)

    def test_no_partial_or_replacement_on_failed_publication(self):
        with patch.object(recipes.os, 'fsync', side_effect=OSError('interrupted')):
            with self.assertRaises(OSError):
                recipes._publish(self.path, b'payload')
        self.assertFalse(list(self.root.iterdir()))
        self.path.symlink_to('missing')
        with self.assertRaises(FileExistsError):
            recipes._publish(self.path, b'payload')
        self.assertTrue(self.path.is_symlink())
        self.assertEqual(list(self.root.iterdir()), [self.path])
        self.path.unlink()
        with patch.object(recipes.os, 'link', side_effect=OSError(errno.ENOTSUP, 'exFAT')):
            recipes._publish(self.path, b'payload')
            with self.assertRaises(FileExistsError):
                recipes._publish(self.path, b'other')
        self.assertEqual(self.path.read_bytes(), b'payload')
        self.assertEqual(list(self.root.iterdir()), [self.path])
