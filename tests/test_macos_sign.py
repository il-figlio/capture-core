from pathlib import Path
import plistlib
import shutil
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import macos_sign as signing


ID = signing.CORE_IDENTIFIER
TEAM = 'ABC1234567'
IDENTITY = '1a' * 20
DEVELOPER = f"""Identifier={ID}
Format=Mach-O thin (arm64)
CodeDirectory v=20500 size=1759 flags=0x10000(runtime) hashes=49+2 location=embedded
Authority=Developer ID Application: Example ({TEAM})
TeamIdentifier={TEAM}
Timestamp=Dec 1, 2026 at 11:00:00 AM
"""


def app_fixture(root, executable):
    app = root / 'Côte 空.app'
    directory = app / 'Contents/MacOS'
    directory.mkdir(parents=True)
    shutil.copy(executable, directory / 'Studio')
    (directory / 'Studio').chmod(0o755)
    metadata = dict(CFBundlePackageType='APPL', CFBundleIdentifier=ID, CFBundleExecutable='Studio')
    (app / 'Contents/Info.plist').write_bytes(plistlib.dumps(metadata))
    return app


@patch.object(sys, 'platform', 'darwin')
class SigningPolicy(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / 'worker'
        self.path.write_bytes(b'fixture')
        calls = patch.object(signing, '_codesign', return_value=DEVELOPER)
        self.cmd = calls.start()
        self.addCleanup(calls.stop)

    def test_developer_id_worker(self):
        signing.sign(self.path, ID, identity=IDENTITY, team_id=TEAM)
        sign, verify, display = self.cmd.call_args_list
        self.assertIn(IDENTITY, sign.args)
        self.assertIn('--timestamp', sign.args)
        self.assertIn('runtime', sign.args)
        self.assertIn('--strict', verify.args)
        self.assertIn('--all-architectures', verify.args)
        requirement = next(arg for arg in verify.args if arg.startswith('-R='))
        for part in (ID, TEAM, 'anchor apple generic', 'certificate leaf[field.1.2.840.113635.100.6.1.13]'):
            self.assertIn(part, requirement)
        self.assertIn('--display', display.args)

    def test_bundle_uses_same_hardened_runtime_and_identity_policy(self):
        app = app_fixture(self.path.parent, self.path)
        bundle = DEVELOPER.replace('Format=Mach-O', 'Format=app bundle with Mach-O')
        self.cmd.return_value = bundle
        signing.sign(app, ID, identity=IDENTITY, team_id=TEAM, bundle=True)
        sign, verify, display = self.cmd.call_args_list
        self.assertIn('runtime', sign.args)
        self.assertIn('--timestamp', sign.args)
        self.assertIn('--strict', verify.args)
        self.assertEqual(display.args[-1], app)
        for text in [DEVELOPER, bundle.replace('(runtime)', '()'), bundle.replace('Timestamp=', ''),
                     bundle.replace(TEAM, 'OTHER12345')]:
            self.cmd.return_value = text
            with self.assertRaises(ValueError):
                signing.verify_signature(app, ID, team_id=TEAM, bundle=True)

    def test_refuse_misidentified_or_linked_app_before_signing(self):
        app = app_fixture(self.path.parent, self.path)
        alias = app.with_name('Alias.app')
        alias.symlink_to(app)
        parent = app.with_name('redirect')
        parent.symlink_to(app.parent)
        for path in (alias, self.path, app.parent, parent / app.name):
            with self.assertRaises(ValueError):
                signing.sign(path, ID, bundle=True)
        with self.assertRaises(ValueError):
            signing.sign(app, ID)
        with self.assertRaises(ValueError):
            signing.sign(app, ID, image=True, bundle=True)
        with self.assertRaisesRegex(ValueError, 'identifier'):
            signing.sign(app, 'com.other.app', bundle=True)
        link = app / 'Contents/copy'
        link.symlink_to(self.path)
        with self.assertRaisesRegex(ValueError, 'link'):
            signing.sign(app, ID, bundle=True)
        link.unlink()
        (app / 'Contents/MacOS/Studio').unlink()
        with self.assertRaisesRegex(ValueError, 'executable'):
            signing.sign(app, ID, bundle=True)
        (app / 'Contents/Info.plist').write_bytes(b'<?xml')
        with self.assertRaisesRegex(ValueError, 'Info.plist'):
            signing.sign(app, ID, bundle=True)
        self.cmd.assert_not_called()

    def test_disk_image_has_no_runtime_flag(self):
        self.cmd.return_value = DEVELOPER.replace('Mach-O thin (arm64)', 'disk image').replace('(runtime)', '()')
        signing.sign(self.path, ID, identity=IDENTITY, team_id=TEAM, image=True)
        self.assertNotIn('--options', self.cmd.call_args_list[0].args)
        with self.assertRaisesRegex(ValueError, 'Mach-O'):
            signing.verify_signature(self.path, ID, team_id=TEAM)

    def test_rejects_incomplete_or_wrong_metadata(self):
        for field in ('Identifier=', 'TeamIdentifier=', 'Authority=Developer ID Application:',
                      'Timestamp=', '(runtime)', 'Format=Mach-O'):
            self.cmd.return_value = DEVELOPER.replace(field, 'changed')
            with self.subTest(field=field), self.assertRaises(ValueError):
                signing.verify_signature(self.path, ID, team_id=TEAM)
        self.cmd.return_value = DEVELOPER
        with self.assertRaisesRegex(ValueError, 'ad hoc'):
            signing.verify_signature(self.path, ID)
        with self.assertRaisesRegex(ValueError, 'disk image'):
            signing.verify_signature(self.path, ID, team_id=TEAM, image=True)

    def test_refuses_invalid_inputs_before_signing(self):
        for identity, team in [(IDENTITY, None), (None, TEAM), ('-', TEAM), ('', ''), (IDENTITY, 'bad')]:
            with self.subTest(team=team), self.assertRaises(ValueError):
                signing.sign(self.path, ID, identity=identity, team_id=team)
        with self.assertRaises(ValueError):
            signing.sign(self.path, 'invalid identifier')
        link = self.path.with_name('link')
        link.symlink_to(self.path)
        with self.assertRaises(ValueError):
            signing.sign(link, ID)
        self.cmd.assert_not_called()


class Rehearsal(unittest.TestCase):
    @unittest.skipUnless(sys.platform == 'darwin', 'macOS codesign required')
    def test_offline_application_signature(self):
        original = Path(signing.__file__).parent / 'target/debug/capture-pixels'
        if not original.is_file():
            self.skipTest('build the local worker first with cargo build --bin capture-pixels')
        with TemporaryDirectory() as tmp:
            app = app_fixture(Path(tmp), original)
            data = app / 'Contents/Resources/runtime.txt'
            data.parent.mkdir()
            data.write_text('fixture')
            signing.sign(app, ID, bundle=True)
            signing.verify_signature(app, ID, bundle=True)
            data.write_text('changed')
            with self.assertRaises(ValueError):
                signing.verify_signature(app, ID, bundle=True)

    @unittest.skipUnless(sys.platform == 'darwin', 'macOS codesign required')
    def test_offline_worker_signature(self):
        original = Path(signing.__file__).parent / 'target/debug/capture-pixels'
        if not original.is_file():
            self.skipTest('build the local worker first with cargo build --bin capture-pixels')
        with TemporaryDirectory() as tmp:
            path = Path(shutil.copy(original, tmp))
            signing.sign(path, ID)
            with self.assertRaises(ValueError):
                signing.verify_signature(path, ID, team_id=TEAM)
            with self.assertRaises(ValueError):
                signing.verify_signature(path, 'com.captureonce.other')
            data = bytearray(path.read_bytes())
            data[len(data) // 2] ^= 1
            path.write_bytes(data)
            with self.assertRaises(ValueError):
                signing.verify_signature(path, ID)
