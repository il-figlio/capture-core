import copy
import unittest

from reconcile import match


def seen(path, inode='1', **opts):
    row = dict(path=path, inode=inode, birth=(1234.25).hex(), size=5, mtime_ns=8, links=1)
    row.update(opts)
    return row


def old(entry, path, inode='1', active=True, **opts):
    return dict(seen(path, inode, **opts), id=entry, active=active)


class Reconcile(unittest.TestCase):
    def test_empty_and_missing(self):
        empty = dict(keep={}, move={}, restore={}, add=[], retire=[])
        self.assertEqual(match([], []), empty)
        self.assertEqual(match([old(9, 'gone'), old(2, 'gone', active=False), old(3, 'also')], []),
                         dict(empty, retire=[3, 9]))
        self.assertEqual(match([], [seen('b'), seen('a')]), dict(empty, add=['a', 'b']))

    def test_determinism_and_no_mutation(self):
        prior = [old(9, 'z'), old(2, 'y', '3'), old(8, 'm', '4'), old(3, 'c', '5', False),
                 old(6, 'e', '6', False), old(7, 'n', '7'), old(5, 't', '8', False)]
        now = [seen('z', other='ignored'), seen('y', '3'), seen('move', '4'), seen('c', '5'),
               seen('d', '6'), seen('u', '11'), seen('a', '12')]
        original = copy.deepcopy((prior, now))
        result = dict(keep={2: 'y', 9: 'z'}, move={8: 'move'}, restore={3: 'c', 6: 'd'},
                      add=['a', 'u'], retire=[7])
        self.assertEqual(repr(match(prior, now)), repr(result))
        self.assertEqual(repr(match(prior[::-1], now[::-1])), repr(result))
        self.assertEqual((prior, now), original)

    def test_replacement_and_edits_do_not_inherit(self):
        for changed in [dict(inode='2'), dict(size=6), dict(mtime_ns=-1),
                        dict(birth=(1234.5).hex()), dict(birth='')]:
            for path in ('a', 'b'):
                with self.subTest(changed=changed, path=path):
                    self.assertEqual(match([old(8, 'a')], [seen(path, **changed)]),
                                     dict(keep={}, move={}, restore={}, add=[path], retire=[8]))

    def test_swap_and_reuse(self):
        self.assertEqual(match([old(10, 'x'), old(5, 'y', '3')], [seen('y'), seen('x', '3')]),
                         dict(keep={}, move={5: 'x', 10: 'y'}, restore={}, add=[], retire=[]))
        self.assertEqual(match([old(10, 'x'), old(5, 'x', '3', False)], [seen('x', '3')]),
                         dict(keep={}, move={}, restore={5: 'x'}, add=[], retire=[10]))

    def test_digest_changes_are_replacements_even_at_the_same_path(self):
        prior = [old(7, 'a', sha256='a' * 64)]
        self.assertEqual(match(prior, [seen('b', sha256='a' * 64)])['move'], {7: 'b'})
        for path in ('a', 'b'):
            self.assertEqual(match(prior, [seen(path, sha256='b' * 64)]),
                             dict(keep={}, move={}, restore={}, add=[path], retire=[7]))
        self.assertEqual(match(prior, [seen('a', '3', sha256='a' * 64)])['retire'], [7])
        prior[0]['active'] = False
        self.assertEqual(match(prior, [seen('a', sha256='a' * 64)])['restore'], {7: 'a'})
        self.assertEqual(match(prior, [seen('a', sha256='b' * 64)])['add'], ['a'])
        del prior[0]['sha256']
        self.assertEqual(match(prior, [seen('a', sha256='a' * 64)])['add'], ['a'])

    def test_digest_coverage_and_format(self):
        for value in (None, 0, '', 'F' * 64, 'f' * 63, 'g' * 64, 'f' * 65):
            with self.assertRaises(ValueError):
                match([], [seen('a', sha256=value)])
        for previous, observed in [([old(1, 'a')], [seen('a', sha256='0' * 64)]),
                                   ([old(1, 'a', sha256='0' * 64)], [seen('a')]),
                                   ([], [seen('a', sha256='0' * 64), seen('b')])]:
            with self.assertRaises(ValueError):
                match(previous, observed)

    def test_hard_links_and_unknown_birth(self):
        for before, after in [({'links': 2}, {}), ({}, {'links': 2}), ({'birth': ''}, {'birth': ''})]:
            for active in (True, False):
                prior = [old(7, 'a', active=active, **before)]
                self.assertEqual(match(prior, [seen('a', **after)])['keep' if active else 'restore'], {7: 'a'})
                self.assertEqual(match(prior, [seen('b', **after)]),
                                 dict(keep={}, move={}, restore={}, add=['b'], retire=[7] if active else []))

    def test_ambiguous_versions_never_guess(self):
        prior = [old(1, 'a'), old(2, 'b')]
        self.assertEqual(match(prior, [seen('a'), seen('c')]),
                         dict(keep={1: 'a'}, move={}, restore={}, add=['c'], retire=[2]))
        self.assertEqual(match(prior, [seen('c')]),
                         dict(keep={}, move={}, restore={}, add=['c'], retire=[1, 2]))
        self.assertEqual(match(prior[:1], [seen('b'), seen('c')]),
                         dict(keep={}, move={}, restore={}, add=['b', 'c'], retire=[1]))
        retired = [old(8, 'a', active=False), old(9, 'a', active=False)]
        self.assertEqual(match(retired, [seen('a')]),
                         dict(keep={}, move={}, restore={}, add=['a'], retire=[]))
        self.assertEqual(match(retired + prior[:1], [seen('a')]),
                         dict(keep={1: 'a'}, move={}, restore={}, add=[], retire=[]))

    def test_version_and_path_precision(self):
        inode = str(2**64 - 1)
        prior = [old(1, 'Café/a.jpg', inode), old(2, 'Café/a.jpg', inode, False, size=8)]
        self.assertEqual(match(prior, [seen('Café/A.jpg', inode)])['move'], {1: 'Café/A.jpg'})

    def test_reject_bad_inputs_without_echoing_data(self):
        for field, invalid in [('path', ['', '.', '..', '/x', 'x/../y', 'x//y', 'x/', 'a\0b', None]),
                               ('inode', [0, '', '0', '01', '-1', '1.2', '１２']),
                               ('birth', [None, 7, '1', 'inf', 'nan', '0x1p500000']),
                               ('size', [None, -2, 0.1, False]), ('mtime_ns', [None, True, 0.1]),
                               ('links', [0, False, 0.1])]:
            for value in invalid:
                bad = dict(seen('private'), **{field: value})
                with self.subTest(field=field, value=value), self.assertRaises(ValueError) as error:
                    match([], [bad])
                self.assertNotIn('private', str(error.exception))
        for prior, now in [(None, []), ([], {}), ([None], []), ([], [{}]), ([], [seen('a'), seen('a', '2')]),
                           ([old(1, 'a'), old(1, 'b')], []), ([old(0, 'a')], []), ([old(True, 'a')], []),
                           ([old(9, 'a', active=1)], []), ([seen('a')], [])]:
            with self.assertRaises(ValueError):
                match(prior, now)
