import unittest
import xmp


class Sidecars(unittest.TestCase):
    def test_round_trip(self):
        for rating in range(-1, 6):
            values = dict(rating=rating, label='Red & blue', tags=['école', 'Bird <flight>'],
                          params={k: xmp.LIMITS[k][0] for k in xmp.CONTROLS})
            self.assertEqual(xmp.decode(xmp.encode(**values)), values)

    def test_element_properties_unknown_metadata_and_prefixes(self):
        raw = b'''<?xpacket begin=""?>
          <r:RDF xmlns:r="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
              xmlns:x="http://ns.adobe.com/xap/1.0/"
              xmlns:c="http://ns.adobe.com/camera-raw-settings/1.0/">
            <r:Description c:Exposure2012="+0.75" c:ProcessVersion="15.4">
              <x:Rating>4.0</x:Rating><x:Label>Green</x:Label>
            </r:Description>
          </r:RDF><?xpacket end="w"?>'''
        self.assertEqual(xmp.decode(raw), dict(rating=4, label='Green', params={'exposure': .75}))

    def test_malformed_and_unsupported_data(self):
        doc = xmp.encode(rating=3, params={'contrast': 22})
        for bad in [b'<', b'x'*(xmp.MAX_BYTES+1), b'<!DOCTYPE x>' + doc, b'\xff',
                    doc.replace(b'"3"', b'"3.5"'), doc.replace(b'"22"', b'"NaN"'),
                    doc.replace(b'"3"', b'"6"'), doc.replace(b'/>', b'><xmp:Rating>5</xmp:Rating></rdf:Description>')]:
            with self.assertRaises(ValueError):
                xmp.decode(bad)
        for invalid in [dict(label='a\x00b'), dict(tags=['a\ud800']), dict(label='\udfff'), dict(tags=['one']*33), dict(rating=True),
                        dict(params={'crop': 2}), dict(params={'contrast': 101})]:
            with self.assertRaises(ValueError):
                xmp.encode(**invalid)

    def test_lenient_keeps_valid_fields_and_lists_the_rest(self):
        good = dict(rating=4, label='Green', params={'exposure': .5})
        self.assertEqual(xmp.decode(xmp.encode(**good), lenient=True), dict(good, skipped=[]))
        doc = xmp.encode(**good, tags=['k0'])
        many = ''.join(f'<rdf:li>k{i}</rdf:li>' for i in range(33)).encode() + b'<rdf:li>' + b'x' * 65 + b'</rdf:li>'
        raw = doc.replace(b'<rdf:li>k0</rdf:li>', many)
        result = xmp.decode(raw, lenient=True)
        skipped = result.pop('skipped')
        self.assertEqual(result, dict(good, tags=[f'k{i}' for i in range(32)]))
        self.assertEqual([row['property'] for row in skipped], ['dc:subject'] * 2)
        self.assertIn('32 keywords', skipped[0]['reason'])
        self.assertIn('64 printable', skipped[1]['reason'])
        for old, new, name, lost in [(b'"4"', b'""', 'xmp:Rating', 'rating'), (b'"4"', b'"9"', 'xmp:Rating', 'rating'),
                                     (b'"0.5"', b'"NaN"', 'crs:Exposure2012', 'params'),
                                     (b'"Green"', b'"' + b'g' * 65 + b'"', 'xmp:Label', 'label')]:
            broken = doc.replace(old, new)
            with self.subTest(name=name, new=new):
                with self.assertRaises(ValueError):
                    xmp.decode(broken)
                result = xmp.decode(broken, lenient=True)
                self.assertEqual([row['property'] for row in result.pop('skipped')], [name])
                self.assertEqual(result, {k: v for k, v in dict(good, tags=['k0']).items() if k != lost})
        for bad in (b'<', b'<!DOCTYPE x>' + doc, doc.replace(b'about=""', b'about="other"'), xmp.encode()):
            with self.assertRaises(ValueError):
                xmp.decode(bad, lenient=True)
