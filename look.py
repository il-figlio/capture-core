"""Capture Once v1 portable looks and development settings, independent of the photo library."""
import base64
import hashlib
import json
import re

if __package__:
    from . import cube
    from .sdk import ASPECT_PRESETS, LIMITS as RECIPE_PARAMS, validate_border
else:
    import cube
    from sdk import ASPECT_PRESETS, LIMITS as RECIPE_PARAMS, validate_border


FORMAT = 'capture-once.look'
MAX_SOURCE = 6 * 1024 * 1024  # Includes one base64-encoded 65³ compiled table.
PROFILES = ('neutral', 'portrait', 'chrome')
LOOK_IDS = (
    'fuji.provia', 'fuji.velvia', 'fuji.astia', 'fuji.classic-chrome', 'fuji.classic-neg', 'fuji.pro-neg-hi',
    'fuji.eterna', 'fuji.acros', 'fuji.acros-r', 'studio.golden-hour', 'studio.faded-matte',
    'provia', 'velvia', 'astia', 'classic_chrome', 'pro_neg_hi', 'pro_neg_std', 'classic_neg', 'eterna',
    'eterna_bleach_bypass', 'nostalgic_neg', 'reala_ace', 'acros', 'acros_r', 'acros_g', 'acros_y', 'monochrome',
)
LOOK_RE = re.compile(r'[a-z0-9][a-z0-9_.:-]{0,63}')
# A SHA-256 has one bit left in its 52nd base32 character.
CUBE_ID = re.compile(r'cube:[a-z2-7]{51}[aq]')
CROP_KEYS = ('x', 'y', 'w', 'h')
MIXER_BANDS = ('red', 'orange', 'yellow', 'green', 'aqua', 'blue', 'purple', 'magenta')
_FIELDS = {'name', 'profile_id', 'look_id', 'params'}
_FRAMING = {'crop', 'rotation', 'border', 'aspect_ratio'}


def number(name, value, lo, hi):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
        raise ValueError(f'{name} must be a number')
    if not lo <= value <= hi:
        raise ValueError(f'{name} must be between {lo} and {hi}')
    return value


def validate_crop(crop):
    if crop is None:
        return None
    if not isinstance(crop, dict) or set(crop) != set(CROP_KEYS):
        raise ValueError('crop must be an object with exactly x, y, w, h (fractions 0..1)')
    c = {k: float(number(f'crop.{k}', crop[k], 0.0, 1.0)) for k in CROP_KEYS}
    if c['w'] <= 0 or c['h'] <= 0 or c['x'] + c['w'] > 1.0001 or c['y'] + c['h'] > 1.0001:
        raise ValueError('crop rectangle must lie inside the image')
    return c


def fields(name, value, keys, *, required=False):
    allowed = set(keys)
    if not isinstance(value, dict) or value.keys() - allowed or (required and value.keys() != allowed):
        relation = 'exactly' if required else 'only'
        raise ValueError(f'{name} must be an object with {relation} {", ".join(keys)}')
    return value


def _validate_curve(value):
    out = {}
    for channel, points in fields('tone_curve', value, ('rgb', 'r', 'g', 'b')).items():
        name = f'tone_curve.{channel}'
        if not isinstance(points, list) or not 2 <= len(points) <= 16:
            raise ValueError(f'{name} must contain 2..16 points')
        out[channel] = []
        for point in points:
            if not isinstance(point, (list, tuple)) or len(point) != 2:
                raise ValueError(f'{name} points must be [x, y] pairs')
            out[channel].append([float(number(name, coord, 0.0, 1.0)) for coord in point])
    return out


def _validate_hsl(name, value, ranges):
    return {k: number(f'{name}.{k}', v, *ranges[k])
            for k, v in fields(name, value, ranges, required=True).items()}


def _validate_grading(value):
    out = {}
    for key, item in fields('color_grading', value,
                                   ('shadows', 'midtones', 'highlights', 'balance', 'blending')).items():
        name = f'color_grading.{key}'
        if key in ('balance', 'blending'):
            out[key] = number(name, item, -100 if key == 'balance' else 0, 100)
        else:
            out[key] = _validate_hsl(name, item, {'h': (0, 360), 's': (0, 100), 'l': (-100, 100)})
    return out


def _validate_mixer(value):
    return {k: _validate_hsl(f'color_mixer.{k}', v, dict.fromkeys('hsl', (-100, 100)))
            for k, v in fields('color_mixer', value, MIXER_BANDS).items()}


STRUCTURED_RECIPE_PARAMS = {'crop': validate_crop, 'tone_curve': _validate_curve, 'color_grading': _validate_grading,
                            'color_mixer': _validate_mixer, 'border': validate_border}


def validate_develop(profile_id, look_id, params):
    if profile_id not in PROFILES:
        raise ValueError(f'profile_id must be one of {", ".join(PROFILES)}')
    if look_id is not None and (not isinstance(look_id, str) or not LOOK_RE.fullmatch(look_id)):
        raise ValueError('look_id must match [a-z0-9][a-z0-9_.:-]{0,63}')
    clean = validate_params(params)
    if 'lut_amount' in clean and not CUBE_ID.fullmatch(look_id or ''):
        raise ValueError('lut_amount requires a 3D color table look_id')
    return clean


def validate_params(params):
    if params is None:
        return {}
    if not isinstance(params, dict):
        raise ValueError('params must be an object')
    out = {}
    for k, v in params.items():
        if k in STRUCTURED_RECIPE_PARAMS:
            out[k] = STRUCTURED_RECIPE_PARAMS[k](v)
        elif k == 'aspect_ratio':
            if v not in ASPECT_PRESETS:
                raise ValueError('aspect_ratio is not a supported preset')
            out[k] = v
        elif k == 'lut_amount':
            out[k] = number(k, v, 0, 1)
        elif k in RECIPE_PARAMS:
            out[k] = number(k, v, *RECIPE_PARAMS[k])
        else:
            raise ValueError(f'unknown recipe parameter {k!r}')
    return out


def unique(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError('Duplicate JSON field')
    return fields


def _settings(data, *, exporting=False):
    if not isinstance(data, dict) or data.keys() != _FIELDS:
        raise ValueError('Provide only name, profile_id, look_id and params')
    name, profile, look, params = (data[k] for k in ('name', 'profile_id', 'look_id', 'params'))
    if (not isinstance(name, str) or not 1 <= len(name.strip()) <= 120 or not name.isprintable()
            or '/' in name or '\\' in name):
        raise ValueError('Use a recipe name of 1–120 printable characters without slashes')
    if not isinstance(params, dict):
        raise ValueError('Expected recipe adjustments')
    if not exporting and params.keys() & _FRAMING:
        raise ValueError('Shared recipes cannot contain framing, rotation or borders')
    clean = validate_develop(profile, look, params)
    if look is not None and look not in LOOK_IDS and not CUBE_ID.fullmatch(look):
        raise ValueError('Unknown film simulation or color table')
    return dict(name=name.strip(), profile_id=profile, look_id=look,
                params={key: value for key, value in clean.items() if key not in _FRAMING})


def _checked_table(raw, look):
    table = cube.restore(raw, look)
    # restore() checks header, domain and content ID. Untrusted binary samples
    # must meet the same limits as values compiled from .cube text.
    for r, g, b, alpha in cube.ROW.iter_unpack(memoryview(raw)[cube.HEADER.size:]):
        if not (-16 <= r <= 16 and -16 <= g <= 16 and -16 <= b <= 16 and alpha == 1):
            raise ValueError('Invalid color table samples')
    return table


def _embedded(data, look):
    if (not isinstance(data, dict) or data.keys() != {'encoding', 'sha256', 'data'}
            or data['encoding'] != 'ccl1-base64' or not isinstance(data['data'], str)):
        raise ValueError('Expected an embedded CCL1 color table')
    try:
        raw = base64.b64decode(data['data'], validate=True)
        if (base64.b64encode(raw).decode('ascii') != data['data']
                or hashlib.sha256(raw).hexdigest() != data['sha256']):
            raise ValueError
        return _checked_table(raw, look)
    except ValueError:
        raise ValueError('Invalid embedded color table or mismatched digest') from None


def parse(source: bytes):
    """Return validated settings and an optional cube.Cube. No reference is resolved here."""
    try:
        if not isinstance(source, bytes) or len(source) > MAX_SOURCE:
            raise ValueError
        doc = json.loads(source.decode('utf-8-sig'), object_pairs_hook=unique)
    except (ValueError, RecursionError):
        raise ValueError('Expected UTF-8 recipe JSON up to 6 MiB with unique fields') from None
    if (not isinstance(doc, dict) or doc.keys() - {'lut'} != _FIELDS | {'format', 'version'}
            or doc['format'] != FORMAT or type(doc['version']) is not int or doc['version'] != 1):
        raise ValueError('Expected a Capture Once look recipe, version 1')
    settings = _settings({key: doc[key] for key in _FIELDS})
    table = _embedded(doc['lut'], settings['look_id']) if 'lut' in doc else None
    return settings, table


def encode(settings, table=None):
    """Return a JSON-ready document. Exclude framing and embed only an explicit, matching LUT."""
    clean = _settings(settings, exporting=True)
    doc = dict(format=FORMAT, version=1, **clean)
    if table is not None:
        if not isinstance(table, cube.Cube) or _checked_table(table.blob, clean['look_id']) != table:
            raise ValueError('Expected a matching compiled color table')
        doc['lut'] = dict(encoding='ccl1-base64', sha256=hashlib.sha256(table.blob).hexdigest(),
                          data=base64.b64encode(table.blob).decode('ascii'))
    return doc


def _canonical(value):
    # JavaScript rewrites 1.0 to 1 when it saves a file. Equivalent curves and
    # slider settings should deduplicate across Python and browser round trips.
    if isinstance(value, dict):
        return {k: _canonical(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_canonical(v) for v in value]
    return int(value) if isinstance(value, float) and value.is_integer() else value


def record(settings):
    """Return the digest and canonical library JSON, excluding any embedded LUT bytes."""
    text = json.dumps(_canonical(_settings(settings)), sort_keys=True, separators=(',', ':'), allow_nan=False)
    return hashlib.sha256(text.encode('ascii')).hexdigest(), text


def identity(settings):
    """Stable SHA-256 of the validated name, profile, look and adjustments."""
    return record(settings)[0]
