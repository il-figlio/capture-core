"""Validate presets and print borders locally. The CLI prints a preview request without contacting a server."""
import argparse
import json
import re
import sys
from pathlib import Path

MAX_BYTES = 16 * 1024
ASPECT_PRESETS = ('original', '1:1', '4:5', '5:4', '2:3', '3:2', '3:4', '4:3', '5:7', '7:5',
                  '8:10', '11:14', '16:9', '21:9', '65:24')
# Multipliers for the common side/top margin and the independently rounded bottom.
_BORDER_WEIGHTS = {'none': (0, 0), 'even': (1, 1), 'polaroid': (1, 3), 'weighted': (1, 3),
                   'museum': (1.5, 2), 'gallery_mat': (1.5, 2)}
BORDER_STYLES = tuple(_BORDER_WEIGHTS)
_SCHEMA = json.loads(Path(__file__).with_name('preset-v1.schema.json').read_text(encoding='utf-8'))
_FIELDS = _SCHEMA['properties']
LIMITS = {name: (field['minimum'], field['maximum'])
          for name, field in _FIELDS['params']['properties'].items()}


def _aspect(value):
    if not isinstance(value, str) or value not in ASPECT_PRESETS:
        raise ValueError('aspect_ratio must be one of: ' + ', '.join(ASPECT_PRESETS))
    return value


def centered_crop_for_aspect(src_aspect, target_ratio):
    """Largest centered crop in normalized image coordinates for a source width / height."""
    if isinstance(target_ratio, str):
        if _aspect(target_ratio) == 'original':
            target_ratio = src_aspect
        else:
            width, height = map(int, target_ratio.split(':'))
            target_ratio = width / height
    # Comparing before conversion also handles integers too large for float().
    if any(type(v) not in (int, float) or not 0 < v <= sys.float_info.max for v in (src_aspect, target_ratio)):
        raise ValueError('source and target aspect ratios must be positive and finite')
    w, h = min(1.0, target_ratio / src_aspect), min(1.0, src_aspect / target_ratio)
    if not w or not h:
        raise ValueError('aspect ratios produce an empty crop')
    return dict(x=(1 - w) / 2, y=(1 - h) / 2, w=w, h=h)


def validate_border(value):
    """Check a structured print border independently of the numeric preset schema."""
    if not isinstance(value, dict) or value.keys() != {'style', 'width_pct', 'color'}:
        raise ValueError('border must be an object with exactly style, width_pct, color')
    if not isinstance(value['style'], str) or value['style'] not in BORDER_STYLES:
        raise ValueError('border.style is not a supported preset')
    if not isinstance(value['color'], str) or not re.fullmatch(r'#[0-9a-fA-F]{6}', value['color']):
        raise ValueError('border.color must be #RRGGBB')
    pct = value['width_pct']
    if isinstance(pct, bool) or not isinstance(pct, (int, float)) or pct != pct:
        raise ValueError('border.width_pct must be a number')
    if not 0 <= pct <= 25:
        raise ValueError('border.width_pct must be between 0 and 25')
    return dict(value)


def _check_print_size(width, height):
    if (type(width) is not int or type(height) is not int or min(width, height) < 1
            or max(width, height) > 24000 or width * height > 100_000_000):
        raise ValueError('expected positive integer print dimensions up to 24000 per edge and 100 megapixels')


def _pixels(value):
    # Swift rounds nonnegative halves upward. Python round() uses ties-to-even.
    whole = int(value)
    return whole + int(value - whole >= 0.5)


def frame_layout(width, height, border=None):
    """Return full print dimensions and four margins for a cropped, oriented photo, in pixels."""
    _check_print_size(width, height)
    side = bottom = 0
    if border is not None:
        border = validate_border(border)
        side_weight, bottom_weight = _BORDER_WEIGHTS[border['style']]
        unit = min(width, height) * border['width_pct'] / 100
        side = _pixels(unit * side_weight)
        bottom = _pixels(unit * bottom_weight)
    width += side * 2
    height += side + bottom
    _check_print_size(width, height)
    return dict(width=width, height=height, left=side, right=side, top=side, bottom=bottom)


def _unique(pairs):
    fields = {}
    for key, value in pairs:
        if key in fields:
            raise ValueError(f'duplicate field {key!r}')
        fields[key] = value
    return fields


def parse_preset(data: bytes):
    """Return numeric edits in canonical control order, with no partial success."""
    if len(data) > MAX_BYTES:
        raise ValueError('preset exceeds 16 KiB')
    try:
        doc = json.loads(data.decode('utf-8'), object_pairs_hook=_unique)
    except RecursionError:
        raise ValueError('preset nesting too deep') from None
    if not isinstance(doc, dict) or doc.keys() != _FIELDS.keys():
        raise ValueError('expected only version, kind and params')
    if (type(doc['version']) not in (int, float) or doc['version'] != _FIELDS['version']['const']
            or doc['kind'] != _FIELDS['kind']['const']):
        raise ValueError('expected a version 1 preset')
    edits = doc['params']
    if not isinstance(edits, dict) or not edits:
        raise ValueError('expected one or more numeric edits')
    for key, value in edits.items():
        if key not in LIMITS:
            raise ValueError(f'unknown control {key!r}')
        low, high = LIMITS[key]
        if type(value) not in (int, float) or not low <= value <= high:
            raise ValueError(f'{key} must be a number between {low} and {high}')
    return {name: edits[name] for name in LIMITS if name in edits}


def script_border(value):
    """The batch script supports a narrower range than a full-size print."""
    if not isinstance(value, dict):
        raise ValueError('border must be an object')
    extra = value.keys() - {'style', 'width_pct', 'color'}
    if extra:
        raise ValueError('Unknown border field(s): ' + ', '.join(sorted(map(str, extra))))
    width = value.get('width_pct', 0)
    style = value.get('style', 'even')
    if type(width) not in (int, float) or not 0 <= width <= 20:
        raise ValueError('border.width_pct must be a number 0..20')
    if style not in ('even', 'polaroid', 'gallery_mat'):
        raise ValueError('border.style must be even, polaroid or gallery_mat')
    border = validate_border(dict(style=style, width_pct=float(width), color=value.get('color', '#ffffff')))
    border['color'] = border['color'].lower()
    return border


def preview_request(data: bytes, entry_ids, *, aspect_ratio=None, border=None):
    """The host chooses the selection and optional layout. Presets supply numeric edits only."""
    if not isinstance(entry_ids, list) or not 1 <= len(entry_ids) <= 500:
        raise ValueError('select 1 to 500 entries')
    if any(type(i) is not int or not 1 <= i < 2**63 for i in entry_ids):
        raise ValueError('entry IDs must be positive signed 64-bit integers')
    params = {'params': parse_preset(data)}
    if aspect_ratio is not None:
        params['aspect_ratio'] = _aspect(aspect_ratio)
        if aspect_ratio != 'original':
            params['geometry'] = 'cached'
    if border is not None:
        params['border'] = script_border(border)
    return dict(script_id='bulk_apply_recipe', dry_run=True, entry_ids=list(dict.fromkeys(entry_ids)), params=params)


def plan_preview_request(data: bytes, rows, draft, *, group=None, aspect_ratio=None, border=None):
    """Recheck a standalone plan against fresh metadata before previewing its ordered IDs."""
    if __package__:
        from .editorial import resume
    else:
        from editorial import resume
    refreshed = resume(rows, draft)
    if 'collection_id' in refreshed:
        raise ValueError('Recheck this bound plan in Capture Once to preserve its photo references')
    groups = refreshed['groups']
    if group is not None:
        if type(group) is not int or not 1 <= group <= len(groups):
            raise ValueError('Choose a group number present in the saved plan')
        groups = [groups[group - 1]]
    ids = [item['id'] for issue in groups for item in issue['items']]
    if not ids:
        raise ValueError('Saved plan has no selected photos')
    if len(ids) > 500:
        raise ValueError('Choose one group for plans with more than 500 photos')
    return preview_request(data, ids, aspect_ratio=aspect_ratio, border=border)


if __name__ == '__main__':
    # Isolated Python omits the sibling editorial module needed for --plan.
    if not __package__:
        sys.path.append(str(Path(__file__).resolve().parent))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('preset', type=Path)
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument('--entries', nargs='+', type=int, help='default is synthetic ID 1')
    selection.add_argument('--plan', type=Path, help='a saved standalone capture-plan v1 JSON file')
    parser.add_argument('--rows', type=Path, help='current metadata from the same collection, required for --plan')
    parser.add_argument('--group', type=int, help='one reviewed group number within --plan, starting at 1')
    parser.add_argument('--border', nargs=3, metavar=('STYLE', 'PERCENT', 'COLOR'),
                        help='even, polaroid or gallery_mat with width 0–20 and quoted #RRGGBB')
    parser.add_argument('--aspect-ratio', choices=ASPECT_PRESETS, help='request a centered crop using cached geometry')
    args = parser.parse_args()
    if (args.plan is None) != (args.rows is None):
        parser.error('provide --plan and --rows together')
    if args.group is not None and args.plan is None:
        parser.error('--group requires --plan')
    try:
        layout = dict(aspect_ratio=args.aspect_ratio)
        if args.border is not None:
            style, pct, color = args.border
            layout['border'] = dict(style=style, width_pct=float(pct), color=color)
        with args.preset.open('rb') as f:
            data = f.read(MAX_BYTES + 1)
        if args.plan is not None:
            if __package__:
                from . import editorial
            else:
                import editorial
            draft = editorial._load_draft(args.plan)
            rows = editorial._load_array(args.rows, 'metadata rows')
            request = plan_preview_request(data, rows, draft, group=args.group, **layout)
        else:
            request = preview_request(data, args.entries or [1], **layout)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    print(json.dumps(request, indent=2, allow_nan=False))
