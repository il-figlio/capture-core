import os
from pathlib import Path
import py_compile
import shutil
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

    def test_bytecode_must_match_the_listed_source(self):
        self.data['sdk.py'] = b'VALUE = 1\n\n\ndef f(x=(1, "a")):\n    return [x for _ in range(2)]\n'
        self.install(self.root, self.data)
        source = self.root / 'sdk.py'
        # Name the caches directly because Apple's Python stores its own elsewhere.
        for level, suffix in enumerate(('', '.opt-1', '.opt-2')):
            cache = self.root / f'__pycache__/sdk.{sys.implementation.cache_tag}{suffix}.pyc'
            py_compile.compile(source, cfile=cache, optimize=level)
            distribution.verify(self.root)
        original = cache.read_bytes()
        planted = self.root.parent / (self.root.name + '-planted.py')
        self.addCleanup(planted.unlink)
        planted.write_bytes(self.data['sdk.py'].replace(b'1', b'2', 1))
        py_compile.compile(planted, cfile=cache, dfile=str(source), optimize=2)
        other = cache.read_bytes()
        for data in (original[:16] + other[16:], original[:20], b'', b'\0' * 16 + original[16:]):
            cache.write_bytes(data)
            with self.subTest(size=len(data)), self.assertRaisesRegex(ValueError, 'unverified bytecode'):
                distribution.verify(self.root)
        cache.unlink()
        for name in ('sdk.cpython-10.pyc', f'extra.{sys.implementation.cache_tag}.pyc'):
            stray = cache.with_name(name)
            stray.write_bytes(original)
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, 'unverified bytecode'):
                distribution.verify(self.root)
            stray.unlink()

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

    def test_runtime_includes_license_and_documented_modules(self):
        from package_runtime import MODULES
        self.assertLessEqual({'LICENSE', 'XMP.md', *distribution.SHARED}, set(MODULES))

    def test_checkout_tools_explain_a_pip_install(self):
        site = self.root / 'site'
        source = Path(distribution.__file__).parent
        shutil.copytree(source, site / 'capture_core', ignore=lambda folder, names: [
            name for name in names if Path(folder) == source and not name.endswith(('.py', '.json'))])
        for module, args, message in [('package_runtime', [], b'source checkout'), ('schema', ['--check'], b'source checkout'),
                                      ('pixels', ['measure', '16', '16'], b'worker not installed')]:
            with self.subTest(module=module):
                env = {k: v for k, v in os.environ.items() if k != 'CARGO_TARGET_DIR'}
                result = subprocess.run([sys.executable, '-B', '-m', 'capture_core.' + module, *args], cwd=site,
                                        env=env, input=bytes(1024), capture_output=True, timeout=10)
                self.assertEqual(result.returncode, 2)
                self.assertNotIn(b'Traceback', result.stderr)
                self.assertIn(message, b' '.join(result.stderr.split()))

    def test_malformed_manifest(self):
        path = self.root / 'SHA256SUMS'
        original = path.read_bytes()
        for suffix in (original, b'broken\n', b'0'*64 + b'  ../outside\n', b'0'*64 + b'  /outside\n'):
            path.write_bytes(original + suffix)
            with self.assertRaises(ValueError):
                distribution.verify(self.root)
