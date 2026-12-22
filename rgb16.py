"""Streaming 16-bit RGB TIFF output for already color-managed pixels. No codec dependencies."""
import json
from struct import pack

MAX_PIXELS = 100_000_000


def recipe_bytes(metadata):
    """Stable ASCII JSON for a TIFF ImageDescription or a JPEG COM marker."""
    if not isinstance(metadata, dict):
        raise ValueError('metadata must be an object')
    data = json.dumps(metadata, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('ascii')
    if not 0 < len(data) <= 65533:
        raise ValueError('metadata exceeds one JPEG comment')
    return data


def validate_frame(width, height, icc):
    if (type(width) is not int or type(height) is not int or min(width, height) < 1
            or max(width, height) > 24000 or width * height > MAX_PIXELS):
        raise ValueError('invalid RGB frame dimensions')
    if (not isinstance(icc, bytes) or not 132 <= len(icc) <= 1024 * 1024
            or int.from_bytes(icc[:4], 'big') != len(icc) or icc[16:20] != b'RGB ' or icc[36:40] != b'acsp'):
        raise ValueError('expected a length-matched RGB ICC profile')


def tiff_header(width, height, icc, metadata):
    """Big-endian classic TIFF, uncompressed contiguous RGB, one strip, upright, 300 dpi."""
    validate_frame(width, height, icc)
    desc = recipe_bytes(metadata) + b'\0'
    # Each tuple is tag, field type, count, payload. Inline values occupy up to four bytes.
    fields = [
        (256, 4, 1, pack('>I', width)), (257, 4, 1, pack('>I', height)),
        (258, 3, 3, pack('>HHH', 16, 16, 16)), (259, 3, 1, pack('>H', 1)),
        (262, 3, 1, pack('>H', 2)), (270, 2, len(desc), desc), (273, 4, 1, None),
        (274, 3, 1, pack('>H', 1)), (277, 3, 1, pack('>H', 3)),
        (278, 4, 1, pack('>I', height)), (279, 4, 1, pack('>I', width * height * 6)),
        (282, 5, 1, pack('>II', 300, 1)), (283, 5, 1, pack('>II', 300, 1)),
        (284, 3, 1, pack('>H', 1)), (296, 3, 1, pack('>H', 2)), (34675, 7, len(icc), icc),
    ]
    base = 8 + 2 + 12 * len(fields) + 4
    header = bytearray(pack('>2sHIH', b'MM', 42, 8, len(fields)))
    extra = bytearray()
    for tag, kind, count, payload in fields:
        header.extend(pack('>HHI', tag, kind, count))
        if tag == 273:
            offset_at = len(header)
            header.extend(bytes(4))
        elif len(payload) <= 4:
            header.extend(payload.ljust(4, b'\0'))
        else:
            header.extend(pack('>I', base + len(extra)))
            extra.extend(payload)
            if len(extra) % 2:
                extra.append(0)
    header.extend(bytes(4))
    header[offset_at:offset_at+4] = pack('>I', base + len(extra))
    return bytes(header + extra)


def _write_exact(stream, data, section):
    size = len(data)
    written = stream.write(data)
    if type(written) is not int or written != size:
        raise OSError(f'short TIFF {section} write')
    return size


def write_tiff(stream, width, height, icc, metadata, chunks):
    """Write and flush a fresh staging stream. Return the raster offset. The caller owns close."""
    header = tiff_header(width, height, icc, metadata)
    _write_exact(stream, header, 'header')
    remaining = width * height * 6
    for data in chunks:
        if not isinstance(data, (bytes, bytearray)) or not 0 < len(data) <= remaining:
            raise ValueError('invalid RGB16 chunk')
        remaining -= _write_exact(stream, data, 'raster')
    if remaining:
        raise ValueError('truncated RGB16 raster')
    # A buffered sink can accept the entire frame before its first device write.
    flush = getattr(stream, 'flush', None)
    if flush is not None:
        flush()
    return len(header)
