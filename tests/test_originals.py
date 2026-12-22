"""Offline originals match the independent example pack and the portable CLI."""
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
import originals
import recipes

ROOT = Path(recipes.__file__).resolve().parent

# Published example tables, before any recipe strength was applied.
EXPECTED = {
    'Harbor lights': (.50, '7c50ff930ab7229dc4cde2d187fcc77dfb56d8f58687bae8efe526048178ebf8'),
    'Silver bleach': (.65, '7c941c241de852b20a8b9240463603b12fd61214c31a6d03dd828551fb64499b'),
    'Amber daylight': (.35, '80426fcc76c0bfa5b2bcce5cd88a911280d291c9826be78aca37b531476ad4d4'),
}


class OriginalLooks(unittest.TestCase):
    def setUp(self):
        originals._generate.cache_clear()
        self.addCleanup(originals._generate.cache_clear)

    def test_listing_and_misses_need_no_samples(self):
        with patch.object(cube, 'parse', side_effect=AssertionError):
            rows = originals.catalog()
            self.assertEqual([row['name'] for row in rows], list(EXPECTED))
            self.assertIsNone(originals.table('cube:' + 'a' * 52))
            rows[0]['params'].clear()
            self.assertEqual(originals.catalog()[0]['params']['lut_amount'], .5)

    def test_same_full_strength_table_as_the_original_pack(self):
        for name, transform, params in originals.LOOKS:
            with self.subTest(name=name):
                amount, digest = EXPECTED[name]
                raw, doc = originals.sample(name, transform, params)
                settings, table = look.parse(json.dumps(doc).encode())
                self.assertEqual(settings['params'], params)
                self.assertNotIn('lut_amount', params)
                self.assertEqual(table, cube.parse(raw))
                self.assertEqual(hashlib.sha256(table.blob).hexdigest(), digest)
                generated = originals.table(table.id)
                self.assertEqual(generated, table)
                self.assertIs(generated, originals.table(table.id))
                settings['params']['lut_amount'] = amount
                self.assertIn(dict(settings, size=17, id=look.identity(settings)), originals.catalog())

    def test_generator_drift_fails_without_caching_a_substitute(self):
        key = originals.catalog()[0]['look_id']
        with patch.object(originals, '_source', return_value=(ROOT / 'examples/swap-rb.cube').read_bytes()):
            with self.assertRaisesRegex(ValueError, 'original table ID'):
                originals.table(key)
        self.assertEqual(originals.table(key).id, key)

    def test_list_export_and_no_overwrite(self):
        with TemporaryDirectory() as directory:
            target = Path(directory) / 'Look.capture.json'

            def run(*args, fails=False):
                result = subprocess.run([sys.executable, '-I', '-B', '-S', ROOT / 'recipes.py', 'originals', *args],
                                        cwd=directory, capture_output=True, timeout=10)
                self.assertEqual(result.returncode, 2 if fails else 0, result.stderr)
                if fails:
                    self.assertNotIn(b'Traceback', result.stderr)
                    self.assertEqual(result.stdout, b'')
                else:
                    return json.loads(result.stdout)

            self.assertEqual(run(), dict(ok=True, originals=originals.catalog()))
            run('--name', 'Amber daylight', fails=True)
            run('--output', target, fails=True)
            run('--name', 'Unknown', '--output', target, fails=True)
            self.assertEqual(list(target.parent.iterdir()), [])
            for row in originals.catalog():
                report = run('--name', row['name'], '--output', target)
                source = target.read_bytes()
                self.assertEqual(report, dict(recipes.inspect(source), output_sha256=hashlib.sha256(source).hexdigest()))
                self.assertEqual(report['id'], row['id'])
                self.assertEqual(report['lut_mode'], 'embedded')
                self.assertEqual(report['lut']['id'], row['look_id'])
                run('--name', 'Amber daylight', '--output', target, fails=True)
                self.assertEqual(target.read_bytes(), source)
                target.unlink()
