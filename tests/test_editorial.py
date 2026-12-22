import argparse
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from editorial import arguments, options, parse_brief, plan, restore_notes, resume, resume_options, schedule_csv


class EditorialTests(unittest.TestCase):
    def test_series(self):
        opts = parse_brief("turn @Big Sur into a series of zine's. focus on the black and white landscapes.")
        self.assertEqual(opts, dict(collection='Big Sur', format='zine', tag='landscape', bw=True))
        rows = [dict(id=i, color_mode='bw', rating=i % 5, tags=['Landscapes', 'secret'],
                     note='secret', filename='secret', gps='secret') for i in range(1, 11)]
        rows += [dict(id=11, width=800, height=600, color_mode='bw'),
                 dict(id=12, tags=['Landscape']), dict(id=13, flag='reject'),
                 dict(id=14, tags=['landscape'], color_mode='color')]
        result = plan(rows, **opts)
        self.assertEqual(plan(reversed(rows), **opts), result)
        self.assertNotIn('secret', json.dumps(result))
        self.assertEqual(result['excluded'], dict(rejected=1, missing_tags=1, unknown_color=1, color=1))
        self.assertEqual([len(g['items']) for g in result['groups']], [8, 2])
        self.assertEqual(result['groups'][0]['items'][0]['id'], 4)
        for ids in ([11], [2, 2], [True], ['1'], [0], [13], {}, '3'):
            with self.assertRaises(ValueError):
                plan(rows, ids=ids, **opts)
        self.assertEqual(plan(rows, ids=[3, 2], **opts)['selected'], 2)

    def test_calendar_day_or_unknown(self):
        rows = [dict(id=1, taken_at='2025-02-29'), dict(id=2, taken_at='2024-02-29T22:00:00-08:00'),
                dict(id=3, taken_at='2023-12-01 12:00:00'), dict(id=4, taken_at='2025-01-012'),
                dict(id=5, taken_at='2025-01-01'), dict(id=6)]
        result = plan(rows, collection='Calendar', format='blog', order='chronological')
        items = result['groups'][0]['items']
        self.assertEqual([item['id'] for item in items], [3, 2, 5, 1, 4, 6])
        self.assertEqual([item['day'] for item in items], ['2023-12-01', '2024-02-29', '2025-01-01', None, None, None])

    def test_cli_bad_rows_fail_without_partial_plan(self):
        with tempfile.TemporaryDirectory() as root:
            rows = Path(root) / 'rows.json'
            cli = [sys.executable, '-B', Path(__file__).resolve().parents[1] / 'editorial.py',
                   '--rows', rows, '--collection', 'Demo', '--format', 'zine']
            for data in ['null', '{}', '""', '[{"id":1,"flag":"reject","flag":"pick"}]',
                         '[{"id":1,"width":NaN}]', '[' * 1500 + ']' * 1500]:
                with self.subTest(data=data[:80]):
                    rows.write_text(data)
                    done = subprocess.run(cli, capture_output=True, timeout=10)
                    self.assertEqual(done.returncode, 2, done.stderr)
                    self.assertNotIn(b'Traceback', done.stderr)
                    self.assertEqual(done.stdout, b'')
            rows.write_text('[]')
            self.assertEqual(json.loads(subprocess.check_output(cli, timeout=10))['selected'], 0)

    def test_focus(self):
        opts = parse_brief('Turn @"City Life" into a photo blog, focus on vertical')
        rows = [dict(id=2, width=1, height=2, taken_at='2024-06-03T22:15:57'),
                dict(id=1, width=1, height=2, tags=['b&w']), dict(id=3)]
        result = plan(rows, order='chronological', **opts)
        self.assertEqual(result['format'], 'blog')
        self.assertEqual(result['excluded'], {'unknown_orientation': 1})
        self.assertEqual(result['groups'][0]['items'][0]['id'], 2)
        self.assertEqual(plan(rows, bw=True, **opts)['selected'], 1)
        for bad in ('publish @X', 'turn @X into a book and send', 'turn @X into reels. focus on sunsets'):
            with self.assertRaises(ValueError):
                parse_brief(bad)
        for bad in (dict(size=9), dict(min_rating=-1), dict(bw=1)):
            with self.assertRaises(ValueError):
                plan([], collection='City', format='zine', **bad)


class ResumeTests(unittest.TestCase):
    def setUp(self):
        self.rows = [dict(id=i, rating=4, tags=['landscape', 'bw']) for i in range(1, 6)]
        self.draft = plan(self.rows, collection='Coast', format='carousel', tag='landscape', bw=True,
                          min_rating=3, size=2, ids=[3, 1, 4])
        first, last = self.draft['groups']
        first['release'] = '2028-02-29'
        first['items'][0]['caption'] = '  Café, "break"\n🌊  '
        last['release'] = '2028-03-02'
        last['items'][0]['caption'] = ' =2+2'
        self.original = copy.deepcopy(self.draft)

    def test_resume_fresh_metadata_and_reordered_subset(self):
        first = self.draft['groups'][0]['items'][0]
        first.update(rating=0, pick=True, path='secret', gps='secret', instructions='secret')
        self.draft.update(source_count=500, excluded={'secret': 1}, note='secret')
        self.draft['criteria'].update(ids=[2], collection='secret', path='secret')
        self.rows[2].update(rating=5, taken_at='2026-06-18', filename='secret')
        result = resume(iter(self.rows), self.draft)
        self.assertNotIn('secret', json.dumps(result))
        self.assertEqual(result['source_count'], 5)
        self.assertEqual(result['excluded'], {'omitted': 2})
        updated = result['groups'][0]['items'][0]
        self.assertEqual((updated['id'], updated['rating'], updated['day'], updated['pick']),
                         (3, 5, '2026-06-18', False))
        self.assertEqual(updated['caption'], first['caption'])

        options = resume_options(self.draft)
        options['ids'] = [4, 3]
        refreshed = plan(self.rows, **options)
        refreshed['unavailable_or_nonphoto'] = 7
        result = restore_notes(refreshed, self.draft)
        self.assertEqual(result['unavailable_or_nonphoto'], 7)
        self.assertEqual(result['groups'][0]['release'], '2028-02-29')
        self.assertEqual([i['caption'] for i in result['groups'][0]['items']], [' =2+2', first['caption']])
        self.assertNotIn('release', refreshed['groups'][0])
        self.assertNotIn('caption', refreshed['groups'][0]['items'][0])
        options['ids'] = [2]
        with self.assertRaises(ValueError):
            restore_notes(plan(self.rows, **options), self.draft)
        options['ids'] = []
        self.assertEqual(restore_notes(plan(self.rows, **options), self.draft)['groups'], [])

    def bound_draft(self):
        saved = copy.deepcopy(self.draft)
        saved['collection_id'] = 2**53 - 1
        for group in saved['groups']:
            for item in group['items']:
                item['reference'] = f"{item['id']:064x}"
        return saved

    def test_opaque_bindings_survive_refresh_and_subsets(self):
        bound = self.bound_draft()
        bound['secret'] = 'private'
        bound['groups'][0]['items'][0]['location'] = 'private'
        rows = [dict(row, reference='b' * 64, collection_id=4, name='private') for row in self.rows]
        self.assertEqual(resume(rows, self.draft), self.original)
        self.assertEqual(resume(rows, bound), self.bound_draft())
        self.assertEqual(schedule_csv(bound), schedule_csv(self.draft))
        options = resume_options(bound)
        self.assertEqual(options, resume_options(self.draft))
        options['ids'] = [4, 3]
        refreshed = plan(rows, **options)
        updated = restore_notes(refreshed, bound)
        self.assertEqual(updated['collection_id'], bound['collection_id'])
        self.assertEqual([i['reference'] for i in updated['groups'][0]['items']], [f'{n:064x}' for n in (4, 3)])
        self.assertEqual(restore_notes(updated, bound), updated)
        self.assertEqual(restore_notes(updated, self.draft), updated)
        self.assertNotIn('collection_id', refreshed)
        self.assertNotIn('reference', refreshed['groups'][0]['items'][0])
        options['ids'] = []
        empty = restore_notes(plan(rows, **options), bound)
        self.assertEqual(resume(rows, empty), empty)

    def test_reject_partial_malformed_or_changed_bindings(self):
        saved = self.bound_draft()
        for cid in (0, -1, 2**53, True, 1.0, '1', None):
            with self.subTest(cid=cid), self.assertRaisesRegex(ValueError, 'collection_id'):
                resume_options(dict(saved, collection_id=cid))
        for ref in (None, 2, '', 'f'*63, 'f'*65, 'A'*64, 'j'*64, 'b'*64 + '\n'):
            draft = copy.deepcopy(saved)
            draft['groups'][1]['items'][0]['reference'] = ref
            with self.subTest(ref=ref), self.assertRaisesRegex(ValueError, 'reference'):
                resume_options(draft)
        partial = copy.deepcopy(saved)
        del partial['groups'][1]['items'][0]['reference']
        for draft in (partial, dict(self.draft, collection_id=3)):
            with self.assertRaises(ValueError):
                resume(self.rows, draft)
            with self.assertRaises(ValueError):
                restore_notes(draft, saved)
            with self.assertRaises(ValueError):
                schedule_csv(draft)
        del partial['collection_id']
        with self.assertRaisesRegex(ValueError, 'collection_id'):
            resume_options(partial)
        with self.assertRaisesRegex(ValueError, 'collection_id'):
            restore_notes(dict(saved, collection_id=7), saved)
        swapped = copy.deepcopy(saved)
        a, b = swapped['groups'][0]['items']
        a['reference'], b['reference'] = b['reference'], a['reference']
        with self.assertRaisesRegex(ValueError, 'photo changed'):
            restore_notes(swapped, saved)
        subset = restore_notes(plan(self.rows, **dict(resume_options(saved), ids=[4, 1])), saved)
        del subset['groups'][0]['items'][1]['reference']
        with self.assertRaisesRegex(ValueError, 'reference'):
            restore_notes(subset, saved)
        del subset['collection_id']
        with self.assertRaisesRegex(ValueError, 'collection_id'):
            restore_notes(subset, saved)

    def test_stale_ids_fail_the_whole_plan(self):
        for changed in [dict(flag='reject'), dict(rating=2), dict(tags=['landscape']), dict(id=9)]:
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                resume([dict(self.rows[0], **changed), *self.rows[1:]], self.draft)
        self.assertEqual(self.draft, self.original)

    def test_reject_malformed_draft(self):
        for path, bad in [
            (('version',), [True, 1.0, 2]), (('kind',), ['book']), (('groups',), [None, {}, []]),
            (('collection',), [None, '', '\udfff']), (('format',), ['zip', {}]), (('size',), [None, True, 0, 3]),
            (('selected',), [True, 4]), (('criteria',), [None, {}, []]),
            (('criteria', 'tag'), [[], '']), (('criteria', 'min_rating'), [True, 6]),
            (('criteria', 'bw'), [0]), (('criteria', 'order'), ['reverse']),
            (('groups', 0, 'number'), [True, 0, 2]), (('groups', 1, 'items'), [None, [], ['item']]),
            (('groups', 0, 'release'), [None, 3, '2027-02-29', '2028-04-31', '20280229', '2028-2-9']),
            (('groups', 0, 'items', 0, 'id'), [1, 4, 0, 2**53, True, 3.0, '3']),
            (('groups', 0, 'items', 0, 'caption'), [None, 7, '\ud800', 'a\x00b', 'a' * 2001]),
        ]:
            for value in bad:
                draft = copy.deepcopy(self.draft)
                field = draft
                for step in path[:-1]:
                    field = field[step]
                field[path[-1]] = value
                with self.subTest(path=path, value=repr(value)[:50]), self.assertRaises(ValueError):
                    resume_options(draft)
        self.draft['groups'][0]['items'][0]['caption'] = 'é' * 2000
        self.draft['groups'][0]['release'] = ''
        verified = resume(self.rows, self.draft)
        self.assertNotIn('release', verified['groups'][0])
        self.assertEqual(verified['groups'][0]['items'][0]['caption'], 'é' * 2000)

    def test_csv_matches_browser(self):
        expected = ('"format","group","release_date","position","entry_id","caption"\r\n'
                    '"carousel","1","2028-02-29","1","3","  Café, ""break""\n🌊  "\r\n'
                    '"carousel","1","2028-02-29","2","1",""\r\n'
                    '"carousel","2","2028-03-02","1","4","\' =2+2"')
        self.assertEqual(schedule_csv(self.draft), expected)
        for prefix in ['=', '\t+', ' -', '\ufeff@']:
            self.draft['groups'][1]['items'][0]['caption'] = prefix + 'unsafe'
            self.assertTrue(schedule_csv(self.draft).endswith("\"'" + prefix + 'unsafe"'))

    def test_cli_resume_overrides_and_limits(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            rows, draft, ids = (folder / name for name in ('rows.json', 'draft.json', 'ids.json'))
            rows.write_text(json.dumps(self.rows))
            draft.write_text(json.dumps(self.draft))
            ids.write_text('[4, 2]')

            def run(*args, ok=True):
                cmd = [sys.executable, '-B', Path(__file__).resolve().parents[1] / 'editorial.py',
                       '--rows', rows, *args]
                done = subprocess.run(cmd, capture_output=True, timeout=10)
                self.assertEqual(done.returncode, 0 if ok else 2, done.stderr)
                if not ok:
                    self.assertEqual(done.stdout, b'')
                return done.stdout

            parser = argparse.ArgumentParser()
            arguments(parser)
            args = parser.parse_args(['--resume', str(draft), '--schedule-csv'])
            self.assertEqual(options(args), {'resume': self.draft})
            self.assertEqual(json.loads(run('--resume', draft)), self.draft)
            self.assertEqual(run('--resume', draft, '--schedule-csv'), schedule_csv(self.draft).encode('utf8'))
            result = json.loads(run('--collection', 'Coast', '--format', 'zine', '--ids', ids))
            self.assertEqual([item['id'] for item in result['groups'][0]['items']], [4, 2])
            bound = self.bound_draft()
            draft.write_text(json.dumps(bound))
            self.assertEqual(json.loads(run('--resume', draft)), bound)
            draft.write_text(json.dumps(dict(bound, collection_id=None)))
            run('--resume', draft, ok=False)
            draft.write_text(json.dumps(self.draft))
            ids.write_text('null')
            run('--collection', 'Coast', '--format', 'zine', '--ids', ids, ok=False)
            for flags in [['--collection', 'Other'], ['turn @Coast into zines'], ['--ids', ids], ['--size', '2'],
                          ['--order', 'rating'], ['--bw'], ['--tag', 'landscape'], ['--min-rating', '0'],
                          ['--orientation', 'square'], ['--format', 'carousel']]:
                with self.subTest(flags=flags):
                    run('--resume', draft, *flags, ok=False)
            draft.write_text('{"version":1,' + json.dumps(self.draft)[1:])
            run('--resume', draft, ok=False)
            with draft.open('wb') as stream:
                stream.write(json.dumps(self.draft).encode('ascii'))
                stream.truncate(32 * 1024 * 1024 + 1)
            with self.assertRaisesRegex(ValueError, '32 MiB'):
                options(args)
