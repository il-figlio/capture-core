import errno
import io
import json
import struct
import unittest

from rgb16 import write_tiff, tiff_header, recipe_bytes

ICC = b'\0\0\0\x84' + bytes(12) + b'RGB ' + bytes(16) + b'acsp' + bytes(92)


class RGB16(unittest.TestCase):
    def test_tags_and_low_bits(self):
        data = struct.pack('>6H', 0, 1, 65535, 200, 201, 202)
        out = io.BytesIO()
        meta = dict(recipe='été', exposure=.25)
        offset = write_tiff(out, 2, 1, ICC, meta, [data[:5], data[5:]])
        file = out.getvalue()
        self.assertEqual(file[:8], b'MM\x00*\x00\x00\x00\x08')
        count, = struct.unpack_from('>H', file, 8)
        tags = {}
        for i in range(count):
            tag, kind, n, raw = struct.unpack_from('>HHI4s', file, 10+12*i)
            size = {2: 1, 3: 2, 4: 4, 5: 8, 7: 1}[kind] * n
            pos = int.from_bytes(raw, 'big')
            if size > 4:
                self.assertEqual(pos % 2, 0)
            tags[tag] = raw[:size] if size <= 4 else file[pos:pos+size]
        self.assertEqual(list(tags), sorted(tags))
        self.assertEqual(tags[258], b'\0\x10'*3)
        self.assertEqual(tags[34675], ICC)
        self.assertEqual(json.loads(tags[270][:-1]), meta)
        self.assertEqual(int.from_bytes(tags[273], 'big'), offset)
        self.assertEqual(int.from_bytes(tags[279], 'big'), len(data))
        self.assertEqual(file[offset:], data)

    def test_reject_invalid_inputs(self):
        for w, h, icc in [(True, 1, ICC), (10001, 10000, ICC), (0, 2, ICC), (1, 1, ICC[:-1]),
                          (1, 1, ICC.replace(b'RGB ', b'CMYK')), (1, 1, ICC.replace(b'acsp', b'nope'))]:
            with self.assertRaises(ValueError):
                tiff_header(w, h, icc, {})
        for meta in ([], dict(a=float('nan')), dict(a='x'*65534)):
            with self.assertRaises(ValueError):
                recipe_bytes(meta)
        for chunks in ([bytes(5)], [bytes(7)], [bytes(6), b''], [bytes(6), b'x']):
            with self.assertRaises(ValueError):
                write_tiff(io.BytesIO(), 1, 1, ICC, {}, chunks)
        with self.assertRaises(OSError):
            write_tiff(type('Short', (), {'write': lambda self, b: 1})(), 1, 1, ICC, {}, [bytes(6)])

    def test_reject_bad_raster_counts_without_consuming_more_input(self):
        def chunks():
            yield chunk
            self.fail('consumed more input after a failed write')

        class Sink:
            def write(self, data):
                return count if data == chunk else len(data)

        for chunk, count in ((b'xyz', 1), (b'x', 0), (b'x', None), (b'x', True),
                             (b'x', 1.0), (b'x', -1), (b'x', 2)):
            with self.subTest(chunk=chunk, count=count), self.assertRaisesRegex(OSError, 'raster write'):
                write_tiff(Sink(), 1, 1, ICC, {}, chunks())

    def test_propagate_interrupted_raster_write(self):
        class Interrupted(io.BytesIO):
            def write(self, data):
                if self.tell():
                    raise InterruptedError(errno.EINTR, 'interrupted')
                return super().write(data)

        with Interrupted() as dest:
            with self.assertRaises(InterruptedError):
                write_tiff(dest, 1, 1, ICC, {}, [bytes(6)])
            self.assertEqual(dest.getvalue(), tiff_header(1, 1, ICC, {}))

    def test_buffered_device_failure_before_return(self):
        class Full(io.RawIOBase):
            def writable(self):
                return True

            def write(self, data):
                raise OSError(errno.ENOSPC, 'device full')

        dest = io.BufferedWriter(Full())
        try:
            with self.assertRaises(OSError) as failure:
                write_tiff(dest, 1, 1, ICC, {}, [bytes(6)])
            self.assertEqual(failure.exception.errno, errno.ENOSPC)
            self.assertFalse(dest.closed)
        finally:
            # The caller must also handle a second failure on close.
            try:
                dest.close()
            except OSError as exc:
                self.assertEqual(exc.errno, errno.ENOSPC)
