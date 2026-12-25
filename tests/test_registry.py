"""Offline registry checks. Test registration never writes to the project index."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import registry


def model(**changes):
    return dict(kind='model', version=1, weights=dict(registry.BASELINE, **changes))


class Registry(unittest.TestCase):
    def test_review_uses_digests_and_reports_disagreements(self):
        result = registry.evaluate('detail-first', 'mini-review')
        self.assertEqual((result['pairs'], result['baseline']['correct'], result['candidate']['correct']),
                         (4, 3, 3))
        self.assertNotEqual(result['baseline']['choices'], result['candidate']['choices'])
        self.assertFalse(result['applied'])
        for key in ('model', 'dataset'):
            self.assertRegex(result[key]['sha256'], '^[0-9a-f]{64}$')
        with self.assertRaises(ValueError):
            registry.evaluate('mini-review', 'detail-first')

    def test_only_finite_numeric_models(self):
        invalid = [model(detail=value) for value in (False, -1, 101, None, '1', float('nan'), float('inf'))]
        invalid += [dict(model(), command='run'), model(other=1), dict(model(), version=True),
                    model(**dict.fromkeys(registry.BASELINE, 0))]
        for doc in invalid:
            with self.subTest(doc=doc), self.assertRaises(ValueError):
                registry.validate('model', json.dumps(doc).encode())

    def test_dataset_rejects_private_and_invalid_fields(self):
        frame = dict(sharpness=20, shadow_clip=1, highlight_clip=1, brightness=128)
        for change in [dict(path='file'), dict(brightness=256), dict(sharpness=True),
                       dict(shadow_clip=100, highlight_clip=100), dict(sharpness=float('inf'))]:
            pair = dict(left=frame, right=dict(frame, **change), pick='left')
            doc = dict(kind='dataset', version=1, pairs=[pair])
            with self.subTest(change=change), self.assertRaises(ValueError):
                registry.validate('dataset', json.dumps(doc).encode())

    def test_source_defaults_to_current_directory(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(Path, 'cwd', return_value=Path(temp)):
            self.assertEqual(registry.install('silver-mono'), Path(temp) / 'silver-mono.json')

    def test_interrupted_install_can_be_retried(self):
        with tempfile.TemporaryDirectory() as temp:
            with patch.object(os, 'fsync', side_effect=OSError('full')), self.assertRaises(OSError):
                registry.install('silver-mono', temp)
            self.assertEqual(os.listdir(temp), [])
            self.assertTrue(registry.install('silver-mono', temp).is_file())

    def test_pip_install_is_not_a_source_checkout(self):
        with tempfile.TemporaryDirectory() as temp:
            site = Path(temp).resolve() / 'site-packages'
            core = site / 'capture_core'
            examples = core / 'examples'
            examples.mkdir(parents=True)
            (site / 'capture_core-0.1.1.dist-info').mkdir()
            index = core / 'registry.json'
            index.write_bytes(registry.INDEX.read_bytes())
            for row in registry.catalog():
                if row['kind'] == 'preset':
                    (examples / f"{row['id']}.json").write_bytes(registry.read_item(row))
            rows = [row for row in registry.catalog() if row['kind'] == 'preset']
            index.write_text(json.dumps(rows))
            before = index.read_bytes()
            (examples / 'trial.json').write_bytes((examples / 'soft-light.json').read_bytes())
            with patch.multiple(registry, ROOT=core, INDEX=index), \
                    patch.object(registry, '_user_directory', return_value=site.parent / 'data'):
                with self.assertRaisesRegex(ValueError, 'source checkout'):
                    registry.register(examples / 'trial.json', 'Trial')
                self.assertEqual(index.read_bytes(), before)
                self.assertEqual(registry.install('silver-mono'), site.parent / 'data/silver-mono.json')
                with self.assertRaisesRegex(ValueError, 'outside'):
                    registry.install('silver-mono', core)

    def test_user_destinations(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(Path, 'home', return_value=Path(temp)):
            home = Path(temp)
            with patch.object(registry.sys, 'platform', 'darwin'):
                self.assertEqual(registry._user_directory(), home / 'Library/Application Support/Capture Core/Extensions')
            with patch.object(registry.sys, 'platform', 'linux'):
                for value, base in [('', home / '.local/share'), ('relative', home / '.local/share'),
                                    (str(home / 'my data'), home / 'my data')]:
                    with patch.dict(os.environ, XDG_DATA_HOME=value):
                        self.assertEqual(registry._user_directory(), base / 'capture-core/extensions')

    def test_sealed_bundle_protects_parent_and_sibling_resources(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            app = root / 'Côte 写真.app'
            runtime = app / 'Contents/Resources/Runtime'
            runtime.mkdir(parents=True)
            alias = root / 'alias'
            alias.symlink_to(runtime)
            core = runtime / 'capture_core'
            (core / 'examples').mkdir(parents=True)
            row = next(item for item in registry.catalog() if item['id'] == 'silver-mono')
            (core / 'examples/silver-mono.json').write_bytes(registry.read_item(row))
            index = core / 'registry.json'
            index.write_text(json.dumps([row]))
            with patch.multiple(registry, ROOT=core, INDEX=index), \
                    patch.object(registry, '_user_directory', return_value=alias / 'Extensions'):
                with self.assertRaisesRegex(ValueError, 'outside'):
                    registry.install('silver-mono')
            self.assertFalse((runtime / 'Extensions').exists())
            for path in (app, runtime.parent, runtime, alias):
                with self.assertRaisesRegex(ValueError, 'outside'):
                    registry.install('silver-mono', path)

    def test_protect_embedded_and_standalone_installations(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            for embedded in (True, False):
                package = root / ('CaptureOnce' if embedded else 'Standalone')
                core = package / 'capture_core' if embedded else package
                examples = core / 'examples'
                examples.mkdir(parents=True)
                (package / 'SHA256SUMS').touch()
                if embedded:
                    (package / 'studio_d').mkdir()
                    (package / 'studio_d/__main__.py').touch()
                before = registry.INDEX.read_bytes()
                (core / 'registry.json').write_bytes(before)
                alias = root / (package.name + ' alias')
                alias.symlink_to(examples)
                for path in [package, core, examples, alias]:
                    with self.assertRaisesRegex(ValueError, 'outside'):
                        registry.install('silver-mono', path)
                with patch.multiple(registry, ROOT=core, INDEX=core / 'registry.json'):
                    with self.assertRaisesRegex(ValueError, 'source checkout'):
                        registry.register(examples / 'trial.json', 'Trial')
                    self.assertEqual((core / 'registry.json').read_bytes(), before)
                self.assertFalse((examples / 'silver-mono.json').exists())
                self.assertFalse((package / 'silver-mono.json').exists())

    def test_register_refuses_duplicates_tampering_and_nonlocal_files(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            index = root / 'registry.json'
            index.write_bytes(b'[]')
            models = root / 'examples/models'
            models.mkdir(parents=True)
            item = models / 'trial.json'
            with patch.multiple(registry, ROOT=root, INDEX=index):
                item.write_bytes(b'{"version":1,"version":1,"kind":"model"}')
                with self.assertRaisesRegex(ValueError, 'duplicate'):
                    registry.register(item, 'Trial')
                self.assertEqual(index.read_bytes(), b'[]')
                item.write_text(json.dumps(model()), encoding='utf-8')
                alias = models / 'alias.json'
                alias.symlink_to(item)
                with self.assertRaises(ValueError):
                    registry.register(alias, 'Alias')
                row = registry.register(item, 'Trial')
                self.assertEqual(registry.catalog(), [row])
                original = index.read_bytes()
                with self.assertRaisesRegex(ValueError, 'duplicate'):
                    registry.register(item, 'Duplicate')
                self.assertEqual(index.read_bytes(), original)
                item.write_text(json.dumps(model(detail=7)), encoding='utf-8')
                with self.assertRaisesRegex(ValueError, 'unexpected contents'):
                    registry.install('trial', root)
                self.assertFalse((root / 'trial.json').exists())
