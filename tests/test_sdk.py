"""Conformance checks that run with Python alone."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

import editorial
from sdk import (ASPECT_PRESETS, BORDER_STYLES, LIMITS, MAX_BYTES, centered_crop_for_aspect,
                 frame_layout, parse_preset, plan_preview_request, preview_request, script_border, validate_border)

EXAMPLES = Path(__file__).resolve().parents[1] / 'examples'


def preset(params, **changes):
    return json.dumps(dict({'version': 1, 'kind': 'preset', 'params': params}, **changes)).encode()


class Presets(unittest.TestCase):
    def test_every_example_is_preview_only(self):
        files = sorted(EXAMPLES.glob('*.json'))
        self.assertTrue(files)
        for path in files:
            with self.subTest(path=path):
                data = path.read_bytes()
                preview = preview_request(data, [3, 2, 3])
                self.assertEqual(preview, {'script_id': 'bulk_apply_recipe', 'entry_ids': [3, 2],
                                           'dry_run': True, 'params': {'params': json.loads(data)['params']}})

    def test_all_controls_in_catalog_order(self):
        for index in (0, 1):
            edits = {key: LIMITS[key][index] for key in reversed(LIMITS)}
            result = parse_preset(preset(edits))
            self.assertEqual(result, edits)
            self.assertEqual(list(result), list(LIMITS))

    def test_out_of_bounds_and_non_numbers(self):
        for key, (low, high) in LIMITS.items():
            for bad in [low - 0.01, high + 0.01, False, True, '1', None, [], {}, float('nan'),
                        float('inf'), float('-inf')]:
                with self.subTest(key=key, bad=bad), self.assertRaises(ValueError):
                    parse_preset(preset({key: bad}))

    def test_reject_unknown_or_ambiguous_input(self):
        for raw in [b'', b'\xff', b'[]', b'[' * 2000, b' ' * MAX_BYTES + preset({'grain': 3}),
                    b'{"kind":"preset","version":1,"params":{"grain":1,"grain":2}}',
                    b'{"kind":"preset","version":1,"version":1,"params":{"grain":1}}',
                    preset({}), preset([]), preset({'grain': 1, 'typo': 0})]:
            with self.assertRaises(ValueError):
                parse_preset(raw)

    def test_host_controls_scope(self):
        for change in [dict(version=True), dict(version=2), dict(kind='script'), dict(entry_ids=[2]),
                       dict(path='output'), dict(dry_run=False), dict(script_id='bulk_curate')]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                preview_request(preset({'grain': 1}, **change), [1])
        for ids in [[], [1] * 501, [False], [1.0], [0], [2**63]]:
            with self.assertRaises(ValueError):
                preview_request(preset({'grain': 1}), ids)


class PrintFrames(unittest.TestCase):
    @staticmethod
    def border(style='even', width_pct=10, color='#F0efE1'):
        return dict(style=style, width_pct=width_pct, color=color)

    def test_border_contract_is_separate_from_numeric_presets(self):
        self.assertEqual(BORDER_STYLES, ('none', 'even', 'polaroid', 'weighted', 'museum', 'gallery_mat'))
        self.assertNotIn('border', LIMITS)
        for style in BORDER_STYLES:
            for pct, color in [(0, '#ffffff'), (2.25, '#F0efE1'), (25, '#ABCDEF')]:
                source = self.border(style, pct, color)
                border = validate_border(source)
                self.assertIsNot(border, source)
                self.assertEqual(border, source)
                self.assertIs(type(border['width_pct']), type(pct))
        with self.assertRaises(ValueError):
            parse_preset(preset({'border': self.border()}))

    def test_invalid_borders(self):
        cases = [None, [], {}, dict(self.border(), image='file'), {'color': '#123ABC'}]
        for key, values in [
            ('style', [None, [], 'Even', 'frame']),
            ('width_pct', [False, True, None, '3', -0.1, 25.1, float('nan'), float('inf'), float('-inf')]),
            ('color', [None, 256, '#fff', 'aabbcc', '#fffffg', '#001122FF', '#000000\n']),
        ]:
            cases.extend(dict(self.border(), **{key: value}) for value in values)
        for border in cases:
            with self.subTest(border=border), self.assertRaises(ValueError):
                validate_border(border)
        with self.assertRaises(ValueError):
            frame_layout(120, 60, self.border('none', 0, 'invalid'))

    def test_unframed_and_print_size_limits(self):
        same = dict(width=200, height=120, left=0, right=0, top=0, bottom=0)
        self.assertEqual(frame_layout(200, 120), same)
        self.assertEqual(frame_layout(200, 120, self.border('none', 25)), same)
        for style in BORDER_STYLES:
            self.assertEqual(frame_layout(200, 120, self.border(style, 0)), same)
        self.assertEqual(frame_layout(24000, 1)['width'], 24000)
        self.assertEqual(frame_layout(10000, 10000)['height'], 10000)
        for bad in (0, -1, True, False, '5', 1.0, None, 24001):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                frame_layout(bad, 20)
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                frame_layout(20, bad)
        for w, h in ((10001, 10000), (10000, 10000), (24000, 100), (100, 24000)):
            with self.subTest(w=w, h=h), self.assertRaises(ValueError):
                frame_layout(w, h, self.border())

    def test_margins_use_short_edge_and_independent_half_up_rounding(self):
        for style in ('polaroid', 'weighted'):
            self.assertEqual(frame_layout(480, 640, self.border(style)),
                             dict(width=576, height=832, left=48, right=48, top=48, bottom=144))
            self.assertEqual(frame_layout(125, 100, self.border(style, 2.5)),
                             dict(width=131, height=111, left=3, right=3, top=3, bottom=8))
        for style in ('gallery_mat', 'museum'):
            self.assertEqual(frame_layout(100, 125, self.border(style, 3)),
                             dict(width=110, height=136, left=5, right=5, top=5, bottom=6))
        self.assertEqual(frame_layout(1, 1, self.border('museum', 25)),
                         dict(width=1, height=2, left=0, right=0, top=0, bottom=1))
        self.assertEqual(frame_layout(100, 100, self.border('even', 0.5)),
                         dict(width=102, height=102, left=1, right=1, top=1, bottom=1))


class BatchLayout(unittest.TestCase):
    def test_preset_and_numeric_crops(self):
        self.assertEqual(ASPECT_PRESETS, ('original', '1:1', '4:5', '5:4', '2:3', '3:2', '3:4', '4:3',
                                          '5:7', '7:5', '8:10', '11:14', '16:9', '21:9', '65:24'))
        self.assertEqual(centered_crop_for_aspect(2, 1), dict(x=.25, y=0, w=.5, h=1))
        self.assertEqual(centered_crop_for_aspect(.5, '1:1'), dict(x=0, y=.25, w=1, h=.5))
        for source in (1.5, 2/3, 1):
            self.assertEqual(centered_crop_for_aspect(source, 'original'), dict(x=0, y=0, w=1, h=1))
            for ratio in ASPECT_PRESETS[1:]:
                width, height = map(int, ratio.split(':'))
                crop = centered_crop_for_aspect(source, ratio)
                self.assertEqual(crop, centered_crop_for_aspect(source, width/height))
                self.assertAlmostEqual(source * crop['w'] / crop['h'], width/height)
                self.assertEqual(max(crop['w'], crop['h']), 1)
                self.assertAlmostEqual(2*crop['x'] + crop['w'], 1)
                self.assertAlmostEqual(2*crop['y'] + crop['h'], 1)

    def test_invalid_crop(self):
        for bad in (0, -1, True, None, [], {}, '3:0', '1.5', '1:1 ', float('nan'), float('inf'), 10**5000):
            with self.assertRaises(ValueError):
                centered_crop_for_aspect(bad, 'original')
            with self.assertRaises(ValueError):
                centered_crop_for_aspect(1, bad)
        with self.assertRaises(ValueError):
            centered_crop_for_aspect(1e300, 1e-300)

    def test_batch_layout_is_only_host_selected(self):
        edits = {'exposure': .25}
        data = preset(edits)
        border = dict(style='gallery_mat', color='#F0efE1', width_pct=20)
        request = preview_request(data, [4, 2, 4], aspect_ratio='4:5', border=border)
        self.assertEqual(request, dict(script_id='bulk_apply_recipe', dry_run=True, entry_ids=[4, 2],
                                      params=dict(params=edits, geometry='cached', aspect_ratio='4:5',
                                                  border=dict(style='gallery_mat', color='#f0efe1', width_pct=20.0))))
        self.assertEqual(border['color'], '#F0efE1')
        self.assertEqual(preview_request(data, [1], aspect_ratio='original')['params'],
                         dict(params=edits, aspect_ratio='original'))
        self.assertEqual(preview_request(data, [1], border={})['params'],
                         dict(params=edits, border=dict(style='even', width_pct=0, color='#ffffff')))
        for key, value in [('aspect_ratio', '4:5'), ('geometry', 'cached'), ('border', border)]:
            for document in (preset(edits, **{key: value}), preset({**edits, key: value})):
                with self.assertRaises(ValueError):
                    preview_request(document, [1], aspect_ratio='4:5', border=border)

    def test_script_border_validation_and_defaults(self):
        self.assertEqual(script_border({}), dict(style='even', width_pct=0.0, color='#ffffff'))
        source = dict(width_pct=3, color='#F0efE1')
        normalized = script_border(source)
        self.assertEqual(normalized, dict(style='even', width_pct=3.0, color='#f0efe1'))
        self.assertIs(type(normalized['width_pct']), float)
        self.assertEqual(source, dict(width_pct=3, color='#F0efE1'))
        for style in ('even', 'polaroid', 'gallery_mat'):
            self.assertEqual(script_border(dict(style=style))['style'], style)
        with self.assertRaisesRegex(ValueError, 'Unknown border field'):
            script_border(dict(source, image='x'))
        with self.assertRaisesRegex(ValueError, 'border must be an object'):
            script_border(None)

    def test_batch_layout_rejects_unsupported_requests(self):
        data = preset({'grain': 5})
        for aspect in (1.5, '', '1:2', [], True):
            with self.assertRaises(ValueError):
                preview_request(data, [1], aspect_ratio=aspect)
        for border in [False, [], {'name': 'x'}, {'width_pct': True}, {'width_pct': float('nan')},
                       {'width_pct': 20.01}, {'width_pct': -1}, {'color': 'fff'}, {'style': 'museum'},
                       {'style': 'weighted'}, {'style': 'none'}]:
            with self.assertRaises(ValueError):
                preview_request(data, [1], border=border)

    def test_layout_cli(self):
        path = EXAMPLES / 'soft-light.json'
        cmd = [sys.executable, '-B', EXAMPLES.parent / 'sdk.py', path, '--entries', '3', '2']
        for args, ratio in [([], None), (['--aspect-ratio', '65:24'], '65:24')]:
            output = subprocess.check_output(cmd + args, timeout=10)
            self.assertEqual(json.loads(output), preview_request(path.read_bytes(), [3, 2], aspect_ratio=ratio))


class PlanPreview(unittest.TestCase):
    def setUp(self):
        self.rows = [dict(id=i, rating=i % 5, tags=['landscape'], color_mode='bw') for i in range(1, 11)]
        self.opts = editorial.parse_brief('turn @"Coast" into zines. focus on black and white landscapes')
        self.order = [5, 7, 3, 1, 8, 2, 9, 10, 6, 4]
        self.draft = editorial.plan(self.rows, **self.opts, ids=self.order)
        self.draft['groups'][1]['items'][0]['caption'] = 'Private note'
        self.path = EXAMPLES / 'silver-mono.json'
        self.data = self.path.read_bytes()

    def test_recheck_then_select_in_reviewed_order(self):
        changed = self.rows[::-1] + [dict(id=11, rating=5, tags=['landscape'], color_mode='bw')]
        for group, ids in [(None, self.order), (1, self.order[:8]), (2, self.order[8:])]:
            preview = plan_preview_request(self.data, changed, self.draft, group=group)
            self.assertEqual(preview, preview_request(self.data, ids))
        self.assertEqual(self.draft['groups'][1]['items'][0]['caption'], 'Private note')
        for group in (0, -1, 3, True, 1.0, '1'):
            with self.assertRaises(ValueError):
                plan_preview_request(self.data, changed, self.draft, group=group)

    def test_stale_or_bound_photo_never_yields_partial_batch(self):
        for change in [dict(flag='reject'), dict(tags=[]), dict(color_mode='color')]:
            stale = [dict(self.rows[0], **change)] + self.rows[1:]
            with self.assertRaises(ValueError):
                plan_preview_request(self.data, stale, self.draft, group=2)
        with self.assertRaises(ValueError):
            plan_preview_request(self.data, self.rows[1:], self.draft)
        self.draft['collection_id'] = 17
        for group in self.draft['groups']:
            for item in group['items']:
                item['reference'] = '0' * 64
        with self.assertRaisesRegex(ValueError, 'Capture Once'):
            plan_preview_request(self.data, self.rows, self.draft)

    def test_no_implicit_first_photo_or_truncation(self):
        rows = [dict(id=i, tags=['landscape'], color_mode='bw') for i in range(1, 502)]
        with self.assertRaisesRegex(ValueError, 'no selected'):
            plan_preview_request(self.data, rows, editorial.plan([], **self.opts))
        draft = editorial.plan(rows, **self.opts)
        with self.assertRaisesRegex(ValueError, '500'):
            plan_preview_request(self.data, rows, draft)
        self.assertEqual(plan_preview_request(self.data, rows, draft, group=63)['entry_ids'], list(range(497, 502)))

    def test_plan_cli_and_layout_validation(self):
        with TemporaryDirectory() as temp:
            rows, draft = Path(temp) / 'Coast rows.json', Path(temp) / 'Coast review.json'
            rows.write_text(json.dumps(self.rows))
            draft.write_text(json.dumps(self.draft))
            cmd = [sys.executable, '-I', '-B', '-S', EXAMPLES.parent / 'sdk.py', self.path]
            opts = ['--rows', rows, '--plan', draft]
            result = subprocess.check_output(cmd + opts + ['--group', '2', '--border', 'gallery_mat', '3.5',
                                                           '#CCEEff', '--aspect-ratio', '4:5'], cwd=temp, timeout=5)
            self.assertEqual(json.loads(result), preview_request(self.data, [6, 4], aspect_ratio='4:5',
                             border=dict(style='gallery_mat', width_pct=3.5, color='#cceeff')))

            def invalid(*args):
                result = subprocess.run([*cmd, *args], capture_output=True, cwd=temp, timeout=5)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertNotIn(b'Traceback', result.stderr)
                self.assertEqual(result.stdout, b'')

            for flags in (['--entries', '3', *opts], ['--rows', rows], ['--plan', draft], ['--group', '1'],
                          [*opts, '--group', '3'], ['--border', 'museum', '2', '#ffffff'],
                          ['--border', 'even', 'nan', '#ffffff'], ['--border', 'even', '21', '#ffffff'],
                          ['--border', 'even', '3', 'fff'], ['--border', 'even', 'bad', '#ffffff']):
                invalid(*flags)
            rows.write_text('[{"id":1,"id":2}]')
            invalid(*opts)
            rows.write_text(json.dumps(self.rows))
            draft.write_text('{"kind": "capture-plan", "kind": "capture-plan"}')
            invalid(*opts)
