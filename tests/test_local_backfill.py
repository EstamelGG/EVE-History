from copy import deepcopy
import gzip
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

import collect_history as history
import export
from fleet_archive import FleetArchive
from history_assets import FleetInterrupted, ProtectedBinaryIndex
import local_backfill


FIRST = ['2020-01-01', 1, 2, 'a']
SECOND = ['2020-01-02', 2, 3, 'b']
LAST = ['2020-01-03', 3, 4, 'c']
NEXT = ['2020-01-04', 4, 5, 'd']
ROSTER = {1: {}, 501: {}}
KEY = '01/0123456789abcdef_' + 'c' * 32


def side_rows(build):
    side = dict(build=build, present=True, graphicID=8, iconID=None, verified=True,
                icon=KEY, iconBytes=41, iconPath='res:/icon.png', dna='ship:navy:race', materialSetID=None)
    row = dict(fleet=True, status='partial', before=side, after=side.copy(),
               warnings=[f'Build {build}: Asset missing from resource index: res:/texture.dds'],
               files=[['res:/model.gr2', KEY, KEY, 20, 20, 'hull.geometry'],
                      ['res:/texture.dds', None, None, None, None, 'hull.opaque']])
    absent = dict(history.unavailable(build, build, 'Neither build has a default SOF appearance for this type.'),
                  fleet=True, status='not_applicable')
    for name in ('before', 'after'):
        absent[name]['present'] = False
    return {'1': row, '501': absent}


def report(p, status='ok'):
    row = dict(history.unavailable(p[1], p[2], 'missing texture'), fleet=True, status=status)
    for side in ('before', 'after'):
        row[side].update(present=True, verified=True)
    row['files'] = [['model', 'old', 'new', 10, 20, 'source']]
    if status == 'ok':
        row['warnings'] = []
    return row


class BackfillTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.archive = self.root / 'archive'
        self.cache = self.root / 'cache'
        self.directory = self.cache / 'reports/fleet'
        self.directory.mkdir(parents=True)
        data = self.root / 'data'
        data.mkdir()
        items = [[tid, '', '', 6, 1, None, 0, 0] for tid in ROSTER]
        history.write_script(data / 'catalog.js', 'window.archive',
                             dict(items=items, resources=[], patches=[FIRST, SECOND, LAST]))
        for i, tid in enumerate(ROSTER):
            events = [[i, '', 'iconID', '1', '2', '']]
            detail = ['', {}, [], events, [], {'0': report(FIRST)}]
            history.write_script(data / f'{i}.js', f'window.parts[{i}]', {tid: detail})
        self.save(FIRST, report(FIRST))
        self.save(SECOND, report(SECOND, 'partial'))

    def save(self, p, row):
        target = history.checkpoint_path(self.directory, p)
        history.save_checkpoint(target, {'1': [{}, report(p)], '501': [{}, row]})
        return target

    def pack(self):
        return local_backfill.pack(self.root, self.cache, self.archive)

    def save_side(self, build, rows):
        target = self.cache / 'reports/sides' / f'{build}.json.gz'
        target.parent.mkdir(exist_ok=True)
        target.write_bytes(gzip.compress(json.dumps(rows).encode()))
        return target

    def test_one_sided_evidence_both_directions_and_replay(self):
        for p in (FIRST, SECOND):
            history.checkpoint_path(self.directory, p).unlink()
        snapshots = {b: self.save_side(b, side_rows(b)) for b in (1, 3)}
        original = {b: path.read_bytes() for b, path in snapshots.items()}
        self.save_side(2, {}).write_bytes(b'never read the protected side')
        with patch('history_assets._download', side_effect=AssertionError('network forbidden')), \
                patch('history_assets.iter_fleet', side_effect=AssertionError('engine forbidden')):
            counts = local_backfill.pack(self.root, self.cache, self.archive, [2])
            self.assertEqual((counts['protected'], counts['withSide']), (4, 4))
            self.assertEqual(counts['sidePartial'], 2)
            self.assertEqual(original, {b: path.read_bytes() for b, path in snapshots.items()})
            for path in snapshots.values():
                path.unlink()
            parts = self.daily([FIRST, SECOND, LAST], [0, 1])
        for i, b, known, unknown, columns in (
                (0, 1, 'before', 'after', [KEY, None, 20, None]),
                (1, 3, 'after', 'before', [None, KEY, None, 20])):
            row = parts[0][1][5][str(i)]
            self.assertEqual(row[known], side_rows(b)['1'][known])
            self.assertEqual(row[unknown], history.protected_gap([FIRST, SECOND][i], [2])[unknown])
            self.assertEqual(row['status'], 'unavailable')
            self.assertEqual(row['sideStatus'], 'partial')
            self.assertEqual(row['protectedBuilds'], [2])
            self.assertIn('不能判断新增或移除', row['warnings'][0])
            self.assertEqual(row['warnings'][1:], side_rows(b)['1']['warnings'])
            self.assertEqual(row['files'][0], ['res:/model.gr2', *columns, 'hull.geometry'])
            self.assertEqual(row['files'][1], side_rows(b)['1']['files'][1])
            self.assertIs(parts[1][501][5][str(i)][known]['present'], False)

    def test_invalid_side_cache_blocks_publication(self):
        history.checkpoint_path(self.directory, FIRST).unlink()
        for mutate in (
                lambda r: r.pop('501'), lambda r: r.update({'12': r['1']}),
                lambda r: r['1'].update(fleet=False), lambda r: r['1'].update(status='unavailable'),
                lambda r: r['1']['after'].update(graphicID=9),
                lambda r: r['1']['after'].update(verified=1),
                lambda r: r['1'].update(warnings=['Build 2: other version']),
                lambda r: r['1']['files'][0].__setitem__(2, KEY.replace('c', 'a')),
                lambda r: r['1']['files'][0].__setitem__(4, 3),
                lambda r: r['1']['files'][0].__setitem__(5, ''),
                lambda r: r['1']['files'].append(r['1']['files'][0]),
                lambda r: r.update(side_rows(2))):
            rows = side_rows(1)
            mutate(rows)
            target = self.save_side(1, rows)
            with self.subTest(line=mutate.__code__.co_firstlineno), self.assertRaises(ValueError):
                local_backfill.pack(self.root, self.cache, self.archive, [2])
        for bad in (b'bad gzip', gzip.compress(b'{"1":{},"1":{}}')):
            target.write_bytes(bad)
            with self.assertRaises(ValueError):
                local_backfill.pack(self.root, self.cache, self.archive, [2])
        self.assertFalse(self.archive.exists())

    def test_gap_rejects_injected_protected_evidence(self):
        gap = history.protected_gap(FIRST, [1], side_rows(2)['1'])
        for mutate in (lambda r: r['before'].update(icon=KEY),
                       lambda r: r['after'].update(build=1),
                       lambda r: r['files'][0].__setitem__(1, KEY),
                       lambda r: r['files'][0].__setitem__(3, 0),
                       lambda r: r.update(protectedBuilds=[1, 2]),
                       lambda r: r.update(warnings=[])):
            row = deepcopy(gap)
            mutate(row)
            with self.assertRaises(ValueError):
                history.check_gap(FIRST, row)

    def test_both_protected_skips_side_cache_entirely(self):
        history.checkpoint_path(self.directory, FIRST).unlink()
        with patch.object(history, '_side_cache', side_effect=AssertionError('protected side')):
            counts = local_backfill.pack(self.root, self.cache, self.archive, [1, 2])
        self.assertEqual(counts['protected'], 2)
        first = list(FleetArchive(self.archive).iter_reports())[-1]
        self.assertEqual(first, (FIRST, {tid: history.protected_gap(FIRST, [1, 2]) for tid in ROSTER}))

    def test_daily_manifest_http_403_stops_even_with_side_cache(self):
        self.pack()
        self.save_side(5, side_rows(5))
        parts = {tid // 500: {tid: ['', {}, [], [], []]} for tid in ROSTER}
        denial = HTTPError('test', 403, 'Forbidden', {}, None)
        with patch('history_assets._download', side_effect=denial) as request:
            with self.assertRaisesRegex(FleetInterrupted, '403'):
                export.daily_fleet(self.archive, [FIRST, SECOND, LAST, NEXT],
                                   {3: ROSTER}, parts, dict(ROSTER), self.cache)
            request.assert_called_once()
        self.assertEqual(FleetArchive(self.archive).watermark, LAST)
        self.assertFalse(history.checkpoint_path(self.directory, NEXT).exists())

    def test_cache_only_round_trip(self):
        def inputs():
            return {p: p.read_bytes() for folder in (self.cache, self.root / 'data')
                    for p in folder.rglob('*') if p.is_file()}
        before = inputs()
        argv = ['local_backfill.py', '--site', str(self.root), '--cache', str(self.cache),
                '--archive', str(self.archive)]
        with patch('sys.argv', argv), patch.object(history, 'engine_batches') as engine:
            local_backfill.main()
            self.assertEqual(self.pack()['partial'], 1)
            engine.assert_not_called()
        self.assertEqual(inputs(), before)
        archive = FleetArchive(self.archive)
        self.assertEqual(archive.watermark, LAST)
        self.assertEqual(archive.completed_ids(), [FIRST, SECOND])
        self.assertEqual(list(archive.iter_reports()), [
            (SECOND, {1: report(SECOND), 501: report(SECOND, 'partial')}),
            (FIRST, {1: report(FIRST), 501: report(FIRST)})])

    def test_incomplete_cache_never_publishes(self):
        for row, reason in [(report(SECOND), 'pending'), (report(FIRST, 'unavailable'), 'unavailable'),
                            (dict(report(FIRST, 'partial'), warnings=[' ']), 'undiagnosed')]:
            target = self.save(FIRST, row)
            with self.assertRaisesRegex(ValueError, f"'{reason}': 1"):
                self.pack()
        target.write_bytes(b'broken')
        with self.assertRaisesRegex(ValueError, "'pending': 2"):
            self.pack()
        self.assertFalse(self.archive.exists())

    def test_protected_cli_missing_only_and_round_trip(self):
        first = history.checkpoint_path(self.directory, FIRST)
        first.unlink()
        history.save_checkpoint(first, {'1': [{}, report(FIRST)]})
        history.checkpoint_path(self.directory, SECOND).unlink()
        original = first.read_bytes()
        with self.assertRaises(ValueError):
            self.pack()
        argv = ['local_backfill.py', '--site', str(self.root), '--cache', str(self.cache),
                '--archive', str(self.archive), '--protected-build', '2', '--protected-build', '1']
        with patch('sys.argv', argv), patch.object(history, 'engine_batches') as engine:
            local_backfill.main()
            parts = self.daily([FIRST, SECOND, LAST], [0, 1])
            engine.assert_not_called()
        self.assertEqual(first.read_bytes(), original)
        self.assertFalse(history.checkpoint_path(self.directory, SECOND).exists())
        self.assertEqual(parts[0][1][5]['0'], report(FIRST))
        gap = parts[1][501][5]['0']
        self.assertIs(gap['fleet'], True)
        self.assertEqual(gap['status'], 'unavailable')
        self.assertEqual(gap['protectedBuilds'], [1, 2])
        self.assertEqual(gap['files'], [])
        self.assertIn('官方二进制索引受保护', gap['warnings'][0])
        for side in ('before', 'after'):
            self.assertIsNone(gap[side]['present'])
            self.assertIs(gap[side]['verified'], False)
            self.assertIsNone(gap[side]['dna'])
        for tid in ROSTER:
            self.assertEqual(parts[tid // 500][tid][5]['1']['protectedBuilds'], [2])
        self.assertEqual(FleetArchive(self.archive).watermark, LAST)

    def test_protection_cannot_mask_other_failures(self):
        def pack(*builds):
            return local_backfill.pack(self.root, self.cache, self.archive, builds)
        with self.assertRaisesRegex(ValueError, 'No missing'):
            pack(1)
        target = history.checkpoint_path(self.directory, FIRST)
        target.unlink()
        with self.assertRaisesRegex(ValueError, 'candidates'):
            pack(1, 4)  # Build 4 belongs only to a non-trigger.
        with self.assertRaisesRegex(ValueError, 'pending'):
            pack(3)
        for row in (report(FIRST, 'unavailable'), report(SECOND), history.protected_gap(FIRST, [1])):
            self.save(FIRST, row)
            with self.assertRaises(ValueError):
                pack(1)
        target.write_bytes(b'broken')
        with self.assertRaisesRegex(ValueError, 'Cannot read checkpoint'):
            pack(1)
        self.assertFalse(self.archive.exists())

    def test_daily_protected_index_continues_without_filling_cache(self):
        self.pack()
        later = ['2020-01-05', 5, 6, 'e']
        patches = [FIRST, SECOND, LAST, NEXT, later]
        target = history.checkpoint_path(self.directory, NEXT)
        history.save_checkpoint(target, {'1': [{}, report(NEXT)]})
        original = target.read_bytes()
        after = {tid: report(later) for tid in ROSTER}
        with patch('history_assets.iter_fleet', side_effect=[ProtectedBinaryIndex(4), [after]]) as engine:
            parts = self.daily(patches, [3, 4])
            self.assertEqual(engine.call_count, 2)
        self.assertEqual(parts[0][1][5]['3'], report(NEXT))
        self.assertEqual(parts[1][501][5]['3'], history.protected_gap(NEXT, [4]))
        self.assertEqual(target.read_bytes(), original)
        self.assertEqual(FleetArchive(self.archive).watermark, later)
        with patch('history_assets.iter_fleet', side_effect=AssertionError('unexpected retry')):
            self.assertEqual(parts, self.daily(patches, [3, 4]))

    def test_only_typed_protection_for_matching_build_can_advance(self):
        self.pack()
        for exc in (ProtectedBinaryIndex(), ProtectedBinaryIndex(99), FleetInterrupted('HTTP 403'),
                    FleetInterrupted(ProtectedBinaryIndex.message), TimeoutError()):
            with self.subTest(exc=exc), patch('history_assets.iter_fleet', side_effect=exc):
                with self.assertRaises(type(exc)):
                    self.daily([FIRST, SECOND, LAST, NEXT], [3])
                self.assertEqual(FleetArchive(self.archive).watermark, LAST)
        forged = {tid: history.protected_gap(NEXT, [4]) for tid in ROSTER}
        with patch('history_assets.iter_fleet', return_value=[forged]), self.assertRaises(ValueError):
            self.daily([FIRST, SECOND, LAST, NEXT], [3])
        self.assertEqual(FleetArchive(self.archive).watermark, LAST)
        self.assertFalse(history.checkpoint_path(self.directory, NEXT).exists())

    def test_real_engine_protected_response(self):
        self.pack()
        protected = ['2020-01-04', 1203324, 1203325, 'protected']
        parts = {tid // 500: {tid: ['', {}, [], [], []]} for tid in ROSTER}
        with patch('history_assets._download', return_value=b'This Binary Index is protected.\r\n') as get:
            counts = export.daily_fleet(self.archive, [FIRST, SECOND, LAST, protected],
                                        {3: ROSTER}, parts, dict(ROSTER), self.cache)
            get.assert_called_once()
        self.assertEqual(counts['protected'], 2)
        store = FleetArchive(self.archive)
        self.assertEqual(store.watermark, protected)
        self.assertEqual(list(store.iter_reports())[0], (protected, {
            tid: history.protected_gap(protected, [1203324]) for tid in ROSTER}))

    def test_daily_rejects_inconsistent_gap_metadata(self):
        gap = history.protected_gap(FIRST, [1])
        edits = [dict(protectedBuilds=v) for v in ([], [3], [True], [1, 1], 1, ['1'])]
        edits.extend([dict(status='ok'), dict(warnings=['unrelated']), dict(files=report(FIRST)['files']),
                      dict(before=dict(gap['before'], present=False)), dict(after=dict(gap['after'], dna='fake')),
                      dict(before=dict(gap['before'], verified=0)), dict(fleet=False)])
        for i, edit in enumerate(edits):
            with self.subTest(edit=edit):
                self.archive = self.root / f'bad-{i}'
                store = FleetArchive(self.archive)
                store.append(FIRST, {1: dict(gap, **edit), 501: gap})
                store.publish([FIRST], FIRST)
                with self.assertRaises(ValueError):
                    self.daily([FIRST, SECOND], [])
                self.assertEqual(FleetArchive(self.archive).watermark, FIRST)

    def daily(self, patches, triggers):
        parts = {tid // 500: {tid: ['', {}, [], [], []]} for tid in ROSTER}
        export.daily_fleet(self.archive, patches, dict.fromkeys(triggers, ROSTER), parts,
                           dict(ROSTER), self.cache, offline=True)
        return parts

    def test_reindex_and_non_trigger_watermark(self):
        self.pack()
        inserted = ['2020-01-01', 1, 2, 'aa']
        with patch.object(history, 'engine_batches') as engine:
            parts = self.daily([FIRST, inserted, SECOND, LAST, NEXT], [1, 3])
            engine.assert_not_called()
        self.assertEqual(parts[1][501][5], {'0': report(FIRST), '2': report(SECOND, 'partial')})
        self.assertEqual(FleetArchive(self.archive).watermark, NEXT)
        self.assertEqual(FleetArchive(self.archive).completed_ids(), [FIRST, SECOND])

    def test_failed_trigger_resumes_only_unusable_reports(self):
        self.pack()
        patches = [FIRST, SECOND, LAST, NEXT]
        manifest = self.archive / 'manifest.json'
        original = manifest.read_bytes()
        with patch.object(history, 'engine_batches', return_value=[
                {1: report(NEXT), 501: report(NEXT, 'unavailable')}]):
            with self.assertRaisesRegex(ValueError, "'unavailable': 1"):
                self.daily(patches, [3])
        self.assertEqual(manifest.read_bytes(), original)
        with patch.object(history, 'engine_batches', side_effect=InterruptedError):
            with self.assertRaises(InterruptedError):
                self.daily(patches, [3])
        self.assertEqual(manifest.read_bytes(), original)
        with patch.object(history, 'engine_batches', return_value=[{501: report(NEXT)}]) as engine:
            self.daily(patches, [3])
            self.assertEqual(engine.call_args.args[2], {501: {}})
        self.assertEqual(FleetArchive(self.archive).watermark, NEXT)

    def test_two_new_triggers_publish_together_after_resume(self):
        self.pack()
        later = ['2020-01-05', 5, 6, 'e']
        patches = [FIRST, SECOND, LAST, NEXT, later]
        first = {tid: report(NEXT) for tid in ROSTER}
        with patch.object(history, 'engine_batches', side_effect=[[first], []]):
            with self.assertRaisesRegex(ValueError, 'Incomplete comparison'):
                self.daily(patches, [3, 4])
        self.assertEqual(FleetArchive(self.archive).watermark, LAST)
        with patch.object(history, 'engine_batches', return_value=[
                {tid: report(later) for tid in ROSTER}]) as engine:
            self.daily(patches, [3, 4])
            engine.assert_called_once()
            self.assertEqual(engine.call_args.args[:2], (5, 6))
        self.assertEqual(FleetArchive(self.archive).completed_ids(), [FIRST, SECOND, NEXT, later])
