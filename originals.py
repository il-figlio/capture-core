"""Original display-referred looks. Generate the requested 17³ table on first use."""
from functools import lru_cache
import itertools
from typing import Optional

if __package__:
    from . import cube, look
else:
    import cube
    import look


def harbor(r, g, b, y):
    # Cool low values, copper highlights. Taper both casts at black and white.
    scale = 4 * y * (1 - y)
    cool, warm = scale * (1 - y), scale * y
    return (r + .094 * warm - .064 * cool, g + .029 * cool + .012 * warm,
            b + .065 * cool - .087 * warm)


def bleach(r, g, b, y):
    # Retain just over half the chroma and add a contrast curve to the silver image.
    silver = y * y * (3 - 2 * y)
    return tuple(.54 * c + .46 * silver for c in (r, g, b))


def amber(r, g, b, y):
    # Warm daylight negative with a gentle fade and softer highlights.
    light = y * (1 - y)
    return (.035 + r * .947 + light * .142, .029 + g * .932 + light * .064,
            .046 + b * .895 - light * .075)


# The table IDs are part of published recipes. Keep the seven-decimal source
# precision and red-fastest order below so older files resolve byte for byte.
_ORIGINALS = (
    ('Harbor lights', harbor, dict(highlights=-12, shadows=6), .5,
     'cube:prip7eykw4rj3rgn4liyp7ghpx5vnwhvq2d3v2hp4utajaly5p4a'),
    ('Silver bleach', bleach, dict(contrast=9, texture=8), .65,
     'cube:pskbyja55bjleculsjaemnqdwex5mequymng2a65qkcvd63ejgnq'),
    ('Amber daylight', amber, dict(shadows=10, highlights=-10), .35,
     'cube:qbbg7tdwyc72lmv4zzonrcurckanfeojqjv6pcwkg62tcr3k2tka'),
)
# Full-strength examples retained for tools.make_look_pack.
LOOKS = tuple((name, transform, params.copy()) for name, transform, params, _, _ in _ORIGINALS)
_GENERATORS = {key: (name, transform) for name, transform, _, _, key in _ORIGINALS}


def catalog() -> list[dict]:
    """List independent copies of the recipe settings without generating any samples."""
    rows = []
    for name, _, params, amount, key in _ORIGINALS:
        settings = dict(name=name, profile_id='neutral', look_id=key, params=dict(params, lut_amount=amount))
        rows.append(dict(settings, id=look.identity(settings), size=17))
    return rows


def _source(name, transform):
    steps = 17
    lines = [f'TITLE "{name}"', f'LUT_3D_SIZE {steps}']
    for b, g, r in itertools.product((i / (steps - 1) for i in range(steps)), repeat=3):
        rgb = transform(r, g, b, .2126 * r + .7152 * g + .0722 * b)
        lines.append(' '.join(f'{min(1, max(0, c)):.7f}' for c in rgb))
    return ('\n'.join(lines) + '\n').encode('utf-8')


@lru_cache(maxsize=len(_ORIGINALS))
def _generate(key):
    compiled = cube.parse(_source(*_GENERATORS[key]))
    if compiled.id != key:
        raise ValueError('Generated LUT does not match the original table ID')
    return compiled


def table(key: str) -> Optional[cube.Cube]:
    """Return an immutable, verified table for a built-in cube ID, or None for other IDs."""
    return _generate(key) if key in _GENERATORS else None


def sample(name, transform, params):
    """Return .cube text bytes and a self-contained recipe for the example pack."""
    source = _source(name, transform)
    compiled = cube.parse(source)
    settings = dict(name=name, profile_id='neutral', look_id=compiled.id, params=params)
    return source, look.encode(settings, compiled)
