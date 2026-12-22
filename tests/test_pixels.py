import json
import subprocess
import sys
import unittest

from pixels import BINARY, ROOT, measure, render


def preset(**edits):
    return json.dumps(dict(version=1, kind='preset', params=edits)).encode()


@unittest.skipUnless(BINARY.is_file(), 'run cargo build --locked --offline --bin capture-pixels first')
class Pixels(unittest.TestCase):
    def test_offline_worker_self_test(self):
        result = subprocess.run([BINARY, '--self-test'], env={}, stdin=subprocess.DEVNULL,
                                capture_output=True, timeout=5, check=True)
        self.assertEqual(result.stderr, b'')
        report = json.loads(result.stdout)
        self.assertTrue(report['ok'])
        self.assertEqual(report['checks'], ['measure', 'render'])
        for key in ('version', 'os', 'arch'):
            self.assertTrue(report[key])

    def test_identity_and_saturation(self):
        frame = bytes([255, 0, 0, 123, 255, 255, 255, 0])
        self.assertEqual(render(2, 1, frame, preset(exposure=0)), frame)
        self.assertEqual(render(2, 1, frame, preset(saturation=-100)),
                         bytes([127, 127, 127, 123, 255, 255, 255, 0]))

    def test_channel_clipping_and_hash(self):
        data = bytes([255, 0, 99, 47])*256
        result = measure(16, 16, data)
        self.assertEqual(result['dhash'], '0'*16)
        self.assertEqual(result['at_max_pct'], [100, 0, 0])
        self.assertEqual(result['at_zero_pct'], [0, 100, 0])
        self.assertEqual(result['highlight_clip'], 0)
        self.assertEqual(result['sharpness'], 0)

    def test_no_partial_output(self):
        for args, data in [(['--self-test', 'extra'], b''),
                           (['render', '1', '1', 'exposure=0'], bytes(3)),
                           (['render', '1', '1', 'exposure=0'], bytes(5)),
                           (['render', '1', '1', 'exposure=nan'], bytes(4)),
                           (['render', '1', '1', 'exposure=1', 'exposure=2'], bytes(4)),
                           (['render', '1', '1', 'exposure=1', 'grain=2'], bytes(4)),
                           (['render', '0', '1', 'exposure=1'], b''),
                           (['render', str(2**63), '2', 'exposure=0'], b''),
                           (['measure', '15', '16'], bytes(15*16*4)),
                           (['measure', '16', '16', 'grain=0'], bytes(1024))]:
            with self.subTest(args=args, size=len(data)):
                proc = subprocess.run([BINARY, *args], input=data, capture_output=True, timeout=10)
                self.assertNotEqual(proc.returncode, 0)
                self.assertEqual(proc.stdout, b'')
                self.assertTrue(proc.stderr)

    def test_python_cli_and_sdk(self):
        frame = bytes([255, 0, 0, 17])*256
        script = [sys.executable, '-B', ROOT / 'pixels.py', '--binary', BINARY]
        args = [*script, 'render', '16', '16', '--preset', ROOT / 'examples/silver-mono.json']
        edited = subprocess.check_output(args, input=frame, timeout=10)
        self.assertEqual(len(edited), len(frame))
        self.assertEqual(edited[3::4], frame[3::4])
        self.assertEqual(edited[0::4], edited[1::4])
        record = subprocess.check_output([*script, 'measure', '16', '16'], input=edited, timeout=10)
        self.assertEqual(json.loads(record), measure(16, 16, edited))
        with self.assertRaises(ValueError):
            render(16, 16, frame, preset(exposure=6))
        with self.assertRaises(ValueError):
            measure(16, 16, frame[:-1])
