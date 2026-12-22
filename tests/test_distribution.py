from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

import distribution


class ReleaseChecks(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.data = {name: b'contract' for name in distribution.SHARED}
        self.data.update({name: b'{}' for name in ('registry.json', 'preset-v1.schema.json', 'rules-v1.schema.json')})
        self.data.update({'pixels.py': b'pixels', 'bin/capture-pixels': b'test binary'})
        self.install(self.root, self.data)

    @staticmethod
    def install(root, files):
        for name, data in files.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            if name.startswith(('bin/', '.build/')):
                path.chmod(0o755)
        (root / 'SHA256SUMS').write_bytes(distribution.checksums(files))

    def test_cross_package_comparison(self):
        core = distribution.verify(self.root)
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            app = {'capture_core/' + k: v for k, v in self.data.items() if k not in ('pixels.py', 'bin/capture-pixels')}
            app.update({'REVISION': b'1'*40, '.build/capture-render': b'native', 'studio_d/__main__.py': b'app',
                        'studio_d/web/index.html': b'html', 'studio_d/web/app.css': b'css', 'studio_d/web/app.js': b'ui'})
            self.install(root, app)
            packaged = distribution.verify(root, app=True)
            self.assertEqual(core['core_sha256'], packaged['core_sha256'])
            self.assertNotEqual(core['worker_sha256'], packaged['worker_sha256'])
            app['capture_core/registry.json'] = b'[]'
            self.install(root, app)
            self.assertNotEqual(distribution.verify(root, app=True)['core_sha256'], core['core_sha256'])

    def test_unusable_or_changed_worker(self):
        path = self.root / 'bin/capture-pixels'
        path.chmod(0o644)
        with self.assertRaisesRegex(ValueError, 'not executable'):
            distribution.verify(self.root)
        path.write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'changed'):
            distribution.verify(self.root)
        path.unlink()
        with self.assertRaisesRegex(ValueError, 'missing'):
            distribution.verify(self.root)

    def test_unlisted_files_and_links(self):
        path = self.root / 'extra.py'
        path.write_text('unexpected')
        with self.assertRaisesRegex(ValueError, 'unlisted'):
            distribution.verify(self.root)
        path.unlink()
        path.symlink_to(self.root / 'sdk.py')
        with self.assertRaisesRegex(ValueError, 'link'):
            distribution.verify(self.root)

    def test_self_test_verifies_installation_before_running(self):
        (self.root / 'pixels.py').write_bytes(b'unexpected')
        with self.assertRaisesRegex(ValueError, 'file missing or changed: pixels.py'):
            distribution.self_test(self.root)

    def test_self_test_checks_installed_registry_and_worker(self):
        # Use a complete Python adapter and registry from the checkout
        # with a deliberately incompatible executable and a fresh manifest.
        from package_runtime import MODULES
        import registry

        source = Path(distribution.__file__).parent
        files = {name: (source / name).read_bytes() for name in MODULES}
        for row in registry.catalog():
            files[f"{registry.FOLDERS[row['kind']]}/{row['id']}.json"] = registry.read_item(row)
        files['bin/capture-pixels'] = b'#!/bin/sh\nexit 0\n'
        self.install(self.root, files)
        distribution.verify(self.root)
        with self.assertRaisesRegex(ValueError, 'worker'):
            distribution.self_test(self.root)
        files['examples/soft-light.json'] += b' '
        self.install(self.root, files)
        distribution.verify(self.root)
        with self.assertRaisesRegex(ValueError, 'registry'):
            distribution.self_test(self.root)
        self.assertFalse(list(self.root.rglob('__pycache__')))

    def test_cli_reports_concise_errors(self):
        cli = [sys.executable, '-I', '-B', '-S', distribution.__file__, self.root, '--self-test']
        for option in ([], ['--app']):
            with self.subTest(option=option):
                result = subprocess.run([*cli, *option], capture_output=True, timeout=5)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, b'')
                self.assertNotIn(b'Traceback', result.stderr)
                self.assertIn(b'--app' if option else b'self-test failed', result.stderr)

    def test_malformed_manifest(self):
        path = self.root / 'SHA256SUMS'
        original = path.read_bytes()
        for suffix in (original, b'broken\n', b'0'*64 + b'  ../outside\n', b'0'*64 + b'  /outside\n'):
            path.write_bytes(original + suffix)
            with self.assertRaises(ValueError):
                distribution.verify(self.root)
