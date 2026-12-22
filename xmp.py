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
    if not isinstance(value, str) or not re.fullmatch(r'[^\x00-\x1f\x7f\ufffe\uffff]{1,64}', value.strip()):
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


def decode(data):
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
    fields, edits = {}, {}
    sliders = {_key('crs:' + field): name for name, field in CONTROLS.items()}
    for desc in rdf.findall('rdf:Description', NS):
        if desc.get(_key('rdf:about'), ''):
            raise ValueError('Expected a single unnamed XMP subject')
        for key, value in list(desc.items()) + [(e.tag, e.text or '') for e in desc]:
            if key not in sliders and key not in (_key('xmp:Rating'), _key('xmp:Label'), _key('dc:subject')):
                continue
            if key in fields:
                raise ValueError('Repeated XMP property')
            if key in sliders:
                name = sliders[key]
                edits[name] = _amount(name, float(value))
            elif key == _key('dc:subject'):
                bags = desc.findall('dc:subject/rdf:Bag', NS)
                if len(bags) != 1:
                    raise ValueError('Expected one keyword bag')
                value = _keywords([e.text for e in bags[0].findall('rdf:li', NS)])
            fields[key] = value
    result = {}
    if _key('xmp:Rating') in fields:
        rating = float(fields[_key('xmp:Rating')])
        if not rating.is_integer():
            raise ValueError('Fractional or invalid rating')
        result['rating'] = _rating(int(rating))
    if fields.get(_key('xmp:Label')):
        result['label'] = _text(fields[_key('xmp:Label')])
    if _key('dc:subject') in fields:
        result['tags'] = fields[_key('dc:subject')]
    if edits:
        result['params'] = edits
    if not result:
        raise ValueError('No supported XMP fields')
    return result
