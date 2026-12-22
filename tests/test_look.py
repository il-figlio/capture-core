"""Portable .capture.json compatibility, with no app, catalog, worker or photos."""
import base64
import hashlib
import json
from pathlib import Path
import struct
import unittest
from unittest.mock import patch

import cube
import look
import sdk


TABLE = cube.parse((Path(__file__).resolve().parents[1] / 'examples/swap-rb.cube').read_bytes())
SETTINGS = dict(name='Coast • Été', profile_id='chrome', look_id='classic_chrome',
                params=dict(exposure=.25, profile_amount=1, temperature=6000, tone_curve=dict(rgb=[[0, 0], [1, 1]]),
                            color_grading=dict(shadows=dict(h=20, s=35, l=10)), color_mixer=dict(red=dict(h=-2, s=4, l=6))))
DOCUMENT = dict(format='capture-once.look', version=1, **SETTINGS)


def serialize(doc):
    return json.dumps(doc, ensure_ascii=False).encode()


class Looks(unittest.TestCase):
    def test_existing_id_and_roundtrip(self):
        self.assertEqual(look.encode(SETTINGS), DOCUMENT)
        self.assertEqual(look.parse(b'\xef\xbb\xbf' + serialize(DOCUMENT)), (SETTINGS, None))
        expected = '7c64077dd000190e476c3da8cf7f8140a1aa9fd5bf3e15801e8bff73ff29ca08'
        self.assertEqual(look.identity(SETTINGS), expected)
        equivalent = dict(SETTINGS, params=dict(SETTINGS['params'], profile_amount=1.0))
        self.assertEqual(look.identity(equivalent), expected)
        self.assertNotEqual(look.identity(dict(SETTINGS, name='Coast')), expected)
        self.assertNotEqual(look.identity(dict(SETTINGS, look_id='acros')), expected)
        self.assertNotEqual(look.identity(dict(SETTINGS, params={})), expected)
        self.assertNotEqual(look.identity(dict(SETTINGS, profile_id='neutral')), expected)

    def test_profiles_and_adjustments_at_limits(self):
        for profile in look.PROFILES:
            for key in (*look.LOOK_IDS, None):
                for boundary in (0, 1):
                    params = {k: bounds[boundary] for k, bounds in sdk.LIMITS.items() if k != 'rotation'}
                    settings = dict(SETTINGS, profile_id=profile, look_id=key, params=params)
                    self.assertEqual(look.parse(serialize(look.encode(settings))), (settings, None))
        params = dict(tone_curve={k: [[0, 0], [.2, .5], [1, 1]] for k in ('rgb', 'r', 'g', 'b')},
                      color_grading=dict(balance=-100, blending=100, shadows=dict(h=0, s=0, l=-100),
                                         highlights=dict(h=360, s=100, l=100), midtones=dict(h=150, s=60, l=0)),
                      color_mixer={k: dict(h=100, s=-100, l=0) for k in look.MIXER_BANDS})
        settings = dict(SETTINGS, params=params)
        self.assertEqual(look.parse(serialize(look.encode(settings))), (settings, None))

    def test_framing_is_validated_then_removed_only_on_export(self):
        framing = dict(rotation=-45, border=dict(style='even', color='#FFFFFF', width_pct=10),
                       aspect_ratio='4:5', crop=dict(x=0, y=0, w=.8, h=1))
        for name, value in framing.items():
            params = dict(SETTINGS['params'], **{name: value})
            settings = dict(SETTINGS, params=params)
            self.assertEqual(look.encode(settings), DOCUMENT)
            self.assertIn(name, params)
            with self.assertRaises(ValueError):
                look.parse(serialize(dict(DOCUMENT, params=params)))
            with self.assertRaises(ValueError):
                look.identity(settings)
            with self.assertRaises(ValueError):
                look.encode(dict(SETTINGS, params={name: False}))

    def test_strict_fields_duplicates_and_utf8(self):
        raw = serialize(DOCUMENT)
        for data in (None, raw.decode(), b'null', b'[]', b'\xff', b'[' * 2000, raw + raw,
                     b'{"name":"other",' + raw[1:], raw.replace(b'"shadows":', b'"shadows":0,"shadows":')):
            with self.subTest(data=str(data)[:32]), self.assertRaises(ValueError):
                look.parse(data)
        for change in (dict(version=2), dict(version=1.0), dict(version=True), dict(format='preset'), dict(lut=None)):
            with self.assertRaises(ValueError):
                look.parse(serialize(dict(DOCUMENT, **change)))
        with patch.object(look, 'MAX_SOURCE', len(raw) - 1), self.assertRaises(ValueError):
            look.parse(raw)

    def test_invalid_fields_and_values_never_reach_an_export(self):
        invalid = [dict(name='/private/file'), dict(name='C:\\file'), dict(name='\x00'), dict(name=' '),
                   dict(name='A'*121), dict(profile_id=[]), dict(look_id='cube:' + 'b'*52), dict(look_id='private'),
                   dict(look_id={}), dict(note='secret'), dict(entry_id=1), dict(params=None)]
        for change in (dict(exposure=True), dict(contrast=float('nan')), dict(shadows=float('inf')),
                       dict(temperature=10), dict(tone_curve={'rgb': [[2, .5], [1, 1]]}),
                       dict(tone_curve={'r': [[0, 0]]*17}), dict(color_mixer={'black': dict(h=0, s=0, l=0)}),
                       dict(color_grading=dict(blending=-1)), dict(color_grading=dict(shadows=dict(h=0, l=1))),
                       dict(color_mixer=dict(red=dict(h=0, s=101, l=30))), dict(metadata='secret')):
            invalid.append(dict(params=change))
        for change in invalid:
            with self.subTest(change=change):
                with self.assertRaises(ValueError):
                    look.parse(serialize(dict(DOCUMENT, **change)))
                for operation in (look.encode, look.identity):
                    with self.assertRaises(ValueError):
                        operation(dict(SETTINGS, **change))

    def test_lut_strength_belongs_to_a_table_look_only(self):
        plain = dict(SETTINGS, look_id=TABLE.id)
        for amount in (0, .25, 1):
            params = dict(SETTINGS['params'], lut_amount=amount)
            settings = dict(plain, params=params)
            self.assertEqual(look.validate_develop('neutral', TABLE.id, params), params)
            for table in (None, TABLE):
                doc = look.encode(settings, table)
                self.assertEqual(look.parse(serialize(doc)), (settings, table))
            if amount != 1:
                self.assertNotEqual(look.identity(settings), look.identity(plain))
            for key in (None, 'classic_chrome', 'cube:bad', 'cube:' + 'b'*52):
                with self.assertRaisesRegex(ValueError, 'lut_amount'):
                    look.validate_develop('neutral', key, params)
                with self.assertRaisesRegex(ValueError, 'lut_amount'):
                    look.parse(serialize(dict(DOCUMENT, look_id=key, params=params)))
        for bad in (True, None, '0.5', -.001, 1.000001, float('nan'), float('inf')):
            with self.assertRaisesRegex(ValueError, 'lut_amount'):
                look.validate_params(dict(lut_amount=bad))
        with self.assertRaisesRegex(ValueError, 'unknown control'):
            sdk.parse_preset(serialize(dict(kind='preset', version=1, params=dict(lut_amount=.5))))

    def test_embedded_and_local_references_share_identity(self):
        settings = dict(SETTINGS, look_id=TABLE.id)
        local = look.encode(settings)
        embedded = look.encode(settings, table=TABLE)
        self.assertNotIn('lut', local)
        self.assertEqual(look.parse(serialize(local)), (settings, None))
        parsed, table = look.parse(serialize(embedded))
        self.assertEqual(table, TABLE)
        self.assertEqual(look.identity(parsed), look.identity(settings))
        self.assertEqual(look.encode(parsed, table=table), embedded)
        for change in (dict(encoding='text'), dict(data='!!!'), dict(sha256='0'*64), dict(path='file')):
            with self.assertRaises(ValueError):
                look.parse(serialize(dict(embedded, lut=dict(embedded['lut'], **change))))
        with self.assertRaises(ValueError):
            look.encode(SETTINGS, table=TABLE)
        with self.assertRaises(ValueError):
            look.encode(settings, table=TABLE.blob)

    def test_rehashed_bad_binary_samples_and_domains(self):
        for offset, value in ((8, 20.), (32, float('inf')), (36, -20.), (40, float('nan')), (44, .75)):
            blob = bytearray(TABLE.blob)
            struct.pack_into('<f', blob, offset, value)
            table = cube.Cube(TABLE.size, TABLE.low, TABLE.high, bytes(blob))
            lut = dict(encoding='ccl1-base64', sha256=hashlib.sha256(blob).hexdigest(),
                       data=base64.b64encode(blob).decode('ascii'))
            with self.assertRaises(ValueError):
                look.encode(dict(SETTINGS, look_id=table.id), table)
            with self.assertRaises(ValueError):
                look.parse(serialize(dict(DOCUMENT, look_id=table.id, lut=lut)))
