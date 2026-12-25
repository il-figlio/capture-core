"""Synthetic rule fixtures for the portable SDK. No renderer or catalog required."""
import copy
import json
from pathlib import Path
import re
import unittest

import rules

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / 'examples' / 'rules'
PACK = (EXAMPLES / 'triage.json').read_bytes()
FRAMES = (EXAMPLES / 'frames.json').read_bytes()


def document(**changes):
    return json.dumps(dict(json.loads(PACK), **changes)).encode()


class RuleTests(unittest.TestCase):
    def test_sample_first_match_evidence_and_protections(self):
        result = rules.preview(PACK, FRAMES)
        self.assertTrue(result['dry_run'])
        self.assertEqual((result['count'], result['unmatched']), (4, 1))
        hits = result['hits']
        self.assertEqual([hit['id'] for hit in hits], [3, 1, 5, 4])
        self.assertEqual(hits[0]['label'], 'Print shortlist')
        self.assertEqual(hits[0]['evidence'], {'rating': 5, 'width': 4000})
        self.assertEqual([hit['edit_blocked'] for hit in hits], [False, True, False, True])
        self.assertEqual([hit['edit'] for hit in hits], [{}, {}, {'sharpen': 10}, {}])
        self.assertEqual(hits[2]['tags'], [])
        self.assertEqual(result['scripts'], [
            dict(script_id='bulk_curate', dry_run=True, entry_ids=[3], params={'add_tags': ['review:print']}),
            dict(script_id='bulk_curate', dry_run=True, entry_ids=[1, 4], params={'add_tags': ['review:noise']}),
            dict(script_id='bulk_apply_recipe', dry_run=True, entry_ids=[5], params={'params': {'sharpen': 10}}),
        ])

    def test_order_ascending_descending_ties_missing_and_no_mutation(self):
        rows = json.loads(FRAMES)
        original = copy.deepcopy(rows)
        for order, expected in [('rating', [1, 5, 3, 4]), ('-rating', [3, 1, 5, 4]), ('ext', [1, 3, 4, 5])]:
            spec = rules.parse_rules(document(order=order))
            self.assertEqual([h['id'] for h in rules.plan(spec, reversed(rows))['hits']], expected)
        self.assertEqual(rows, original)

    def test_grouping_batches_and_tag_limit(self):
        spec = rules.parse_rules(PACK)
        rows = [dict(id=i, width=4000, rating=5) for i in range(1, 502)]
        result = rules.plan(spec, rows)
        self.assertEqual([len(s['entry_ids']) for s in result['scripts']], [500, 1])
        self.assertEqual(result['scripts'][1]['entry_ids'], [501])
        for size in (32, 33):
            rows[0]['tags'] = [str(i) for i in range(size)]
            result = rules.plan(spec, rows)
            full, other = result['hits'][:2]
            self.assertEqual((full['id'], full['tags'], full['tags_blocked']), (1, [], True))
            self.assertEqual((other['tags'], other['tags_blocked']), (['review:print'], False))
            self.assertEqual([i for s in result['scripts'] for i in s['entry_ids']], list(range(2, 502)))
        frames = json.dumps(rows[:2]).encode()
        self.assertEqual([h['tags_blocked'] for h in rules.preview(PACK, frames)['hits']], [True, False])

    def test_nan_is_a_missing_measurement(self):
        nan = float('nan')
        spec = rules.parse_rules(document(rules=[dict(label='any', when=[['ext', 'eq', 'raf']], tags=['x'])]))
        for op in rules.OPS:
            check = dict(order='rating', rules=[dict(label='a', when=[['rating', op, 1]])])
            self.assertEqual(rules.plan(check, [dict(id=1, rating=nan)])['count'], 0)
        rows = [dict(id=i, ext='raf', rating=r) for i, r in enumerate((3, nan, 5, None, 4), 1)]
        hits = rules.plan(spec, rows)['hits']
        self.assertEqual([(h['id'], h['sort']) for h in hits], [(3, 5), (5, 4), (1, 3), (2, None), (4, None)])

    def test_equivalent_actions_merge_and_batches_stay_independent(self):
        spec = rules.parse_rules(document(rules=[
            dict(label='A', when=[['ext', 'eq', 'jpg']], tags=[' print ', 'print', 'warm'],
                 edit={'exposure': 1, 'contrast': -4}),
            dict(label='B', when=[['ext', 'eq', 'raf']], tags=['print', 'warm'],
                 edit={'contrast': -4, 'exposure': 1}),
        ]))
        rows = [dict(id=i, ext='jpg' if i % 2 else 'raf') for i in range(1, 504)]
        rows[-2].update(tags=['warm'], flag='reject')
        rows[-1].update(tags=['print', 'warm'], has_recipe=True)
        result = rules.plan(spec, reversed(rows))
        first, last, edit, final_edit, partial = result['scripts']
        for batch in (first, edit):
            self.assertEqual(batch['entry_ids'], list(range(1, 501)))
        for batch in (last, final_edit):
            self.assertEqual(batch['entry_ids'], [501])
        self.assertEqual(partial['entry_ids'], [502])
        self.assertEqual(partial['params'], {'add_tags': ['print']})
        first['params']['add_tags'].clear()
        edit['params']['params'].clear()
        self.assertEqual(last['params']['add_tags'], ['print', 'warm'])
        self.assertEqual(final_edit['params']['params'], {'exposure': 1, 'contrast': -4})
        self.assertEqual(result['hits'][0]['tags'], ['print', 'warm'])
        self.assertEqual(result['hits'][0]['edit'], {'exposure': 1, 'contrast': -4})

    def test_validate_existing_tags_even_on_protected_matches(self):
        spec = rules.parse_rules(PACK)
        row = dict(id=1, ext='raf', iso=6400, has_recipe=True)
        with self.assertRaises(ValueError):
            rules.plan(spec, [dict(row, tags=['bad\0'])])
        self.assertTrue(rules.plan(spec, [dict(row, tags=['noise'] * 32)])['hits'][0]['tags_blocked'])

    def test_host_chooses_selection_and_operation(self):
        request = rules.preview_request(PACK, [3, 2])
        self.assertEqual(request, dict(script_id='rule_plan', dry_run=True, entry_ids=[3, 2],
                                       params=rules.parse_rules(PACK)))
        for bad in [[True], [1.0], [0], [2**63], [1, 1], [], list(range(1, 502))]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                rules.preview_request(PACK, bad)

    def test_strict_contract(self):
        for raw in [b'\xff', b'[' * 2000, b' ' * rules.MAX_BYTES + PACK, b'[]',
                    PACK.replace(b'"kind":', b'"kind":"rules","kind":'),
                    document(version=True), document(kind='script'), document(version=2),
                    document(script_id='bulk_curate'), document(entry_ids=[3]), document(dry_run=False),
                    document(order='--rating'), document(order='path'), document(rules=[])]:
            with self.assertRaises(ValueError):
                rules.parse_rules(raw)
        good = json.loads(PACK)['rules'][0]
        for change in [dict(label=' '), dict(command='run'), dict(when=[]), dict(tags=['bad\x00']),
                       dict(when=[['rating', 'lte', float('nan')]]), dict(when=[['iso', 'eq', True]]),
                       dict(when=[['ext', 'gte', 'a']]), dict(when=[['path', 'eq', 'file']]),
                       dict(edit={'crop': 1}), dict(edit={'exposure': 6}), dict(edit={'grain': True})]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                rules.parse_rules(document(rules=[dict(good, **change)]))
        with self.assertRaises(ValueError):
            rules.parse_rules(document(rules=[good, good]))

    def test_fixtures_require_well_typed_metadata(self):
        for rows in [[], [None], [{}, {}], [{'id': 1}] * 2, [{'id': True}], [{'id': 1, 'path': 'x'}],
                     [{'id': 1, 'ext': []}], [{'id': 1, 'iso': '6400'}], [{'id': 1, 'has_recipe': 1}]]:
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                rules.preview(PACK, json.dumps(rows).encode())

    def test_schema_order_tracks_available_fields(self):
        schema = json.loads((ROOT / 'rules-v1.schema.json').read_bytes())
        order = re.compile(schema['properties']['order']['pattern'])
        for field in rules.FIELDS:
            self.assertIsNotNone(order.fullmatch(field))
            self.assertIsNotNone(order.fullmatch('-' + field))
        self.assertIsNone(order.fullmatch('path'))
