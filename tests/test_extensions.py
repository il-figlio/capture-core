"""Registry and transform checks use only the bundled, synthetic examples."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import subprocess

import registry
from transform import transform

SOURCE = (registry.ROOT / 'examples/soft-light.json').read_bytes()


def program(*steps):
    return json.dumps(dict(kind='transform', version=1, steps=steps)).encode()


class Extensions(unittest.TestCase):
    def test_catalog_and_copy(self):
        with TemporaryDirectory() as directory:
            for item in registry.catalog():
                dest = registry.install(item['id'], Path(directory))
                registry.validate(item['kind'], dest.read_bytes())
                with self.assertRaises(FileExistsError):
                    registry.install(item['id'], Path(directory))
            with self.assertRaises(ValueError):
                registry.install('unknown', Path(directory))
            with self.assertRaises(ValueError):
                registry.read_item(dict(item, sha256='0' * 64))

    def test_worker(self):
        gentle = (registry.ROOT / 'examples/transforms/gentle.json').read_bytes()
        result = transform(gentle, SOURCE)
        self.assertEqual(result['params'], dict(exposure=0.125, highlights=-12, shadows=8, vibrance=4))
        steps = program(['set', 'grain', 4], ['add', 'grain', 6], ['scale', 'contrast', 0.5])
        edited = transform(steps, SOURCE)['params']
        self.assertEqual(edited['grain'], 10)
        self.assertNotIn('contrast', edited)
        with self.assertRaises(ValueError):
            transform(program(['set', 'grain', -1], ['set', 'grain', 20]), SOURCE)

    def test_limits_before_dispatch(self):
        with patch('transform.subprocess.run') as run:
            for step in (['run', 'grain', 1], ['set', 'path', 5], ['add', 'grain', True],
                         ['add', 'grain', float('nan')], 1, {}):
                with self.assertRaises(ValueError):
                    transform(program(step), SOURCE)
            with self.assertRaises(ValueError):
                transform(program(*([['set', 'grain', 5]] * 33)), SOURCE)
            run.assert_not_called()
            run.side_effect = subprocess.TimeoutExpired('worker', 3)
            with self.assertRaisesRegex(ValueError, 'timed out'):
                transform(program(['set', 'grain', 5]), SOURCE)
