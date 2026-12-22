import subprocess
import sys
import unittest

import cube
from pixels import BINARY, ROOT, apply_cube

PATH = ROOT / 'examples/swap-rb.cube'
DATA = PATH.read_bytes()


class CubeTests(unittest.TestCase):
    def test_compiled_round_trip(self):
        table = cube.parse(DATA)
        self.assertEqual(table, cube.restore(table.blob, table.id))
        self.assertEqual(cube.parse(b'\xef\xbb\xbfTITLE "test"\r\n' + DATA.replace(b'\n', b'\r\n')), table)
        self.assertEqual(cube.parse(b'LUT_3D_INPUT_RANGE 0 1\n' + DATA), table)
        self.assertNotEqual(cube.parse(b'DOMAIN_MIN -1 -1 0\n' + DATA).id, table.id)
        for bad in [b'', table.blob[:-1], table.blob[:-1] + b'\0', table.blob + b'x']:
            with self.assertRaises(ValueError):
                cube.restore(bad, table.id)

    def test_reject_ambiguous_and_bad_inputs(self):
        for bad in [b'', b'\xff', b'\0'+DATA, DATA + b'0 0 1', DATA[:-3], b'LUT_1D_SIZE 2\n'+DATA,
                    b'1 2 3\n'+DATA, b'DOMAIN_MIN 1 1 1\n'+DATA, b'LUT_3D_SIZE 2\n'+DATA,
                    DATA+b'DOMAIN_MIN 0 0 0', b'DOMAIN_MIN 0 0 0\nLUT_3D_INPUT_RANGE 0 1\n'+DATA,
                    b'LUT_3D_SIZE 66\n', b'COMMENT foo\n'+DATA, b' '*(cube.MAX_BYTES+1)]:
            with self.assertRaises(ValueError):
                cube.parse(bad)
        for token in [b'nan', b'-inf', b'1e400', b'1_0', b'0.1.1', b'17']:
            with self.assertRaises(ValueError):
                cube.parse(DATA.replace(b'0 0 0', b'0 '+token+b' 0'))

    def test_bad_strength_rejected_before_worker(self):
        for bad in (None, True, '0.5', float('inf'), float('nan'), -.001, 1.000000001):
            with self.assertRaisesRegex(ValueError, 'amount'):
                apply_cube(1, 1, bytes(4), DATA, amount=bad, binary='unused')

    @unittest.skipUnless(BINARY.is_file(), 'build capture-pixels')
    def test_srgb_strength_worker_cli_and_sdk(self):
        frame = bytes([255, 0, 0, 0, 35, 80, 163, 42])
        half = bytes([128, 0, 128, 0, 99, 80, 99, 42])
        self.assertEqual(apply_cube(2, 1, frame, DATA, amount=0), frame)
        self.assertEqual(apply_cube(2, 1, frame, DATA, amount=.5), half)
        self.assertEqual(apply_cube(2, 1, frame, DATA, amount=1), apply_cube(2, 1, frame, DATA))
        # Interpolate unclipped table output. Blending a clipped .cube result would give 64.
        bright = DATA.replace(b'0 0 1\n', b'0 0 2\n')
        self.assertEqual(apply_cube(1, 1, frame[:4], bright, amount=.25), bytes([191, 0, 128, 0]))
        cli = [sys.executable, '-I', '-B', '-S', ROOT / 'pixels.py', 'cube', '2', '1', '--cube', PATH]
        blob = cube.parse(DATA).blob
        worker = [BINARY, 'cube', '2', '1', str(len(blob))]
        for cmd, data in ((cli, frame), (worker, blob + frame)):
            self.assertEqual(subprocess.check_output([*cmd, '--amount', '.5'], input=data), half)
            for bad in ('nan', 'inf', '1.000000001', '-0.1'):
                result = subprocess.run([*cmd, '--amount', bad], input=data, capture_output=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(b'amount', result.stderr)
                self.assertFalse(result.stdout)
        result = subprocess.run([*cli[:5], 'measure', '16', '16', '--amount', '.5'],
                                input=bytes(16*16*4), capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b'--amount', result.stderr)

    @unittest.skipUnless(BINARY.is_file(), 'build capture-pixels')
    def test_portable_renderer(self):
        frame = bytes([255, 0, 0, 0, 35, 80, 163, 42])
        expected = bytes([0, 0, 255, 0, 163, 80, 35, 42])
        self.assertEqual(apply_cube(2, 1, frame, DATA), expected)
        self.assertEqual(apply_cube(2, 1, frame, b'DOMAIN_MAX 0.5 1 1\n'+DATA),
                         bytes([0, 0, 255, 0, 163, 80, 70, 42]))
        cmd = [sys.executable, '-B', ROOT / 'pixels.py', 'cube', '2', '1', '--cube', PATH]
        self.assertEqual(subprocess.check_output(cmd, input=frame), expected)
        with self.assertRaises(ValueError):
            apply_cube(2, 1, frame[:-1], DATA)
