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
        for invalid in [dict(label='a\x00b'), dict(tags=['one']*33), dict(rating=True),
                        dict(params={'crop': 2}), dict(params={'contrast': 101})]:
            with self.assertRaises(ValueError):
                xmp.encode(**invalid)
