"""Read or create a bounded UTF-8 XMP sidecar. Operates on bytes, never originals."""
import re
from xml.etree import ElementTree as ET

if __package__:
    from .sdk import LIMITS
else:
    from sdk import LIMITS

MAX_BYTES = 256 * 1024
NS = dict(x='adobe:ns:meta/', rdf='http://www.w3.org/1999/02/22-rdf-syntax-ns#',
          xmp='http://ns.adobe.com/xap/1.0/', dc='http://purl.org/dc/elements/1.1/',
          crs='http://ns.adobe.com/camera-raw-settings/1.0/')
CONTROLS = dict(exposure='Exposure2012', contrast='Contrast2012', highlights='Highlights2012',
                shadows='Shadows2012', whites='Whites2012', blacks='Blacks2012',
                saturation='Saturation', vibrance='Vibrance', clarity='Clarity2012', dehaze='Dehaze',
                texture='Texture')
for prefix, uri in NS.items():
    ET.register_namespace(prefix, uri)


def _key(name):
    prefix, local = name.split(':')
    return '{' + NS[prefix] + '}' + local


def _text(value):
    if not isinstance(value, str) or not re.fullmatch(r'[^\x00-\x1f\x7f\ufffe\uffff\ud800-\udfff]{1,64}', value.strip()):
        raise ValueError('Expected 1 to 64 printable characters')
    return value.strip()


def _keywords(values):
    if not isinstance(values, list) or len(values) > 32:
        raise ValueError('Expected at most 32 keywords')
    return list(dict.fromkeys(_text(v) for v in values))


def _rating(value):
    if type(value) is not int or not -1 <= value <= 5:
        raise ValueError('Rating must be an integer from -1 to 5')
    return value


def _amount(key, value):
    lo, hi = LIMITS[key]
    if type(value) not in (int, float) or not lo <= value <= hi:
        raise ValueError(f'{key} must be a number between {lo} and {hi}')
    return value


def encode(*, rating=None, label=None, tags=None, params=None):
    """Encode supported fields only. Reject unsupported edits to prevent silent loss."""
    root = ET.Element(_key('x:xmpmeta'))
    desc = ET.SubElement(ET.SubElement(root, _key('rdf:RDF')), _key('rdf:Description'),
                         {_key('rdf:about'): ''})
    if rating is not None:
        desc.set(_key('xmp:Rating'), str(_rating(rating)))
    if label is not None:
        desc.set(_key('xmp:Label'), _text(label))
    if tags is not None:
        bag = ET.SubElement(ET.SubElement(desc, _key('dc:subject')), _key('rdf:Bag'))
        for tag in _keywords(tags):
            ET.SubElement(bag, _key('rdf:li')).text = tag
    if params is not None:
        if not isinstance(params, dict) or params.keys() - CONTROLS.keys():
            raise ValueError('Unsupported Camera Raw edits')
        for name, value in params.items():
            desc.set(_key('crs:' + CONTROLS[name]), str(_amount(name, value)))
    return ET.tostring(root, encoding='utf-8', xml_declaration=True)


def _bag(desc, lenient):
    """Return keywords and the reasons any were left out. Strict callers raise on the first problem."""
    bags = desc.findall('dc:subject/rdf:Bag', NS)
    if len(bags) != 1:
        raise ValueError('Expected one keyword bag')
    values = [e.text for e in bags[0].findall('rdf:li', NS)]
    if not lenient:
        return _keywords(values), []
    kept, reasons = [], []
    for value in values:
        try:
            value = _text(value)
        except ValueError as exc:
            reasons.append(str(exc))
            continue
        if value not in kept:
            if len(kept) == 32:
                reasons.append('Expected at most 32 keywords')
            else:
                kept.append(value)
    return kept, reasons


def decode(data, *, lenient=False):
    """Return supported fields. Any invalid one rejects the document by default.

    With lenient=True, keep the valid fields and add a skipped list of property
    and reason pairs, with one row per omitted value. Malformed documents still fail.
    """
    if len(data) > MAX_BYTES:
        raise ValueError('XMP exceeds 256 KiB')
    text = data.decode('utf-8-sig')
    if '<!DOCTYPE' in text or '<!ENTITY' in text or '\0' in text:
        raise ValueError('Expected UTF-8 XMP without custom entities')
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        raise ValueError('Invalid XMP document') from None
    rdf = root if root.tag == _key('rdf:RDF') else root.find('rdf:RDF', NS)
    if rdf is None:
        raise ValueError('Missing RDF metadata')
    names = {_key(name): name for name in ('xmp:Rating', 'xmp:Label', 'dc:subject')}
    names.update({_key('crs:' + field): 'crs:' + field for field in CONTROLS.values()})
    sliders = {'crs:' + field: name for name, field in CONTROLS.items()}
    seen, fields, edits, skipped = set(), {}, {}, []

    def read(desc, name, value):
        if name in seen:
            raise ValueError('Repeated XMP property')
        seen.add(name)
        if name in sliders:
            edits[sliders[name]] = _amount(sliders[name], float(value))
        elif name == 'dc:subject':
            tags, reasons = _bag(desc, lenient)
            skipped.extend(dict(property=name, reason=reason) for reason in reasons)
            if tags or not reasons:
                fields['tags'] = tags
        elif name == 'xmp:Rating':
            rating = float(value)
            if not rating.is_integer():
                raise ValueError('Fractional or invalid rating')
            fields['rating'] = _rating(int(rating))
        elif value:
            fields['label'] = _text(value)

    for desc in rdf.findall('rdf:Description', NS):
        if desc.get(_key('rdf:about'), ''):
            raise ValueError('Expected a single unnamed XMP subject')
        for key, value in list(desc.items()) + [(e.tag, e.text or '') for e in desc]:
            if key not in names:
                continue
            try:
                read(desc, names[key], value)
            except ValueError as exc:
                if not lenient:
                    raise
                skipped.append(dict(property=names[key], reason=str(exc)))
    result = {name: fields[name] for name in ('rating', 'label', 'tags') if name in fields}
    if edits:
        result['params'] = edits
    if not result and not skipped:
        raise ValueError('No supported XMP fields')
    if lenient:
        result['skipped'] = skipped
    return result
