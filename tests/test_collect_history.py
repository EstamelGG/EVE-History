import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import collect_history as history
import export
import update


OLD = '01/0123456789abcdef_' + '1' * 32
NEW = '01/0123456789abcdef_' + '2' * 32
PATCHES = [['2020-01-01', 10, 12, 'first'], ['2020-01-02', 11, 12, 'second']]
HINT = dict(graphicID=7, path='res:/icons/7_64.png', old=OLD, new=NEW, iconIDChange=False)


def fake_engine(before, after, batch, cache, offline):
    assert offline
    return {tid: history.unavailable(before, after, 'fixture') for tid in batch}


def fleet_report(before, after):
    report = dict(history.unavailable(before, after, 'fixture'), fleet=True)
    report['before']['present'] = False
    report['after']['present'] = None
    return report


def fleet_engine(before, after, batch, cache, *, offline, batch_size):
    assert offline
    ids = list(batch)
    for start in range(0, len(ids), batch_size):
        yield {tid: fleet_report(before, after) for tid in ids[start:start + batch_size]}


class HistoryTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def test_export_with_explicit_graphic_and_blueprint_icons(self):
        # A numeric filename in icons.jsonl is not necessarily a graphic ID.
        types = [{'_key': 1, 'iconID': 25}, {'_key': 2, 'graphicID': 7},
                 {'_key': 3, 'graphicID': 7, 'iconID': 25}, {'_key': 4},
                 {'_key': 5, 'graphicID': 7}, {'_key': 6, 'graphicID': 88}]
        for name, rows in [('types', types), ('graphics', [{'_key': 7, 'iconFolder': 'res:/Ships/'}]),
                           ('icons', [{'_key': 25, 'iconFile': 'res:/UI/Icons/88_64.png'}])]:
            (self.root / f'{name}.jsonl').write_text(''.join(json.dumps(row) + '\n' for row in rows))
        (self.root / 'db').mkdir()
        db = sqlite3.connect(self.root / 'db/item_db.sqlite')
        db.executescript('''
            CREATE TABLE types(type_id,zh_name,en_name,categoryID,category_zh_name,
                category_en_name,groupID,group_zh_name,group_en_name,icon_filename);
            CREATE TABLE dogmaAttributes(attribute_id,zh_name,en_name,attribute_key);
            CREATE TABLE typeAttributes(type_id,attribute_id,value);
            INSERT INTO dogmaAttributes VALUES(100,'','test','key');
            INSERT INTO typeAttributes VALUES(1,100,3);
        ''')
        for row in types:
            tid = row['_key']
            db.execute("INSERT INTO types VALUES(?, '', 'name', ?, '', '', 1, '', '', 'x.png')",
                       (tid, 9 if tid == 5 else 6))
        db.commit()
        db.close()
        with ZipFile(self.root / 'icons.zip', 'w') as images:
            images.writestr('x.png', b'fixture')
        files = {name: [[1, OLD, NEW, 'cid']] for name in
                 ['ui/icons/88_64.png', 'ships/7_64.png', 'ships/7_64_bp.png', 'unused.gr2']}
        changes = {3: [[1, '图标', 'iconID', '22', '25', 'cid']],
                   4: [[1, '图标', 'iconID', '25', 'None', 'cid']],
                   8: [[1, '图标', 'iconID', '20', '21', 'cid']]}
        site = self.root / 'site'
        state = dict(build=12)
        (self.root / 'cache').mkdir()
        (self.root / 'cache/file-sizes.json').write_text(json.dumps(dict(builds={}, sizes={NEW[-32:]: 321})))
        with (patch.object(history, 'run_engine', side_effect=fake_engine) as engine,
              patch.object(export, 'urlopen', side_effect=AssertionError('Unexpected download'))):
            export.build((PATCHES, changes, files, {8: 'old'}), state, site, self.root,
                         self.root / 'icons.zip', self.root / 'cache/icons', fleet=False, offline=True)
        batch = engine.call_args.args[2]
        self.assertEqual(set(batch), {1, 2, 3, 4, 5, 8})
        self.assertEqual(batch[1]['path'], 'res:/ui/icons/88_64.png')
        self.assertIsNone(batch[1]['graphicID'])
        self.assertEqual(batch[2]['path'], 'res:/ships/7_64.png')
        self.assertFalse(batch[2]['iconIDChange'])
        self.assertTrue(batch[3]['iconIDChange'])
        self.assertEqual(batch[3]['graphicID'], 7)
        self.assertEqual(batch[3]['path'], batch[1]['path'])
        self.assertEqual(batch[5]['path'], 'res:/ships/7_64_bp.png')
        self.assertTrue(batch[8]['iconIDChange'])
        self.assertEqual(batch[8]['path'], '')
        catalog = history.read_script(site / 'data/catalog.js', 'window.archive')
        shard = history.read_script(site / 'data/0.js', 'window.parts[0]')
        self.assertIsNone(catalog['pathBuild'])
        self.assertEqual(len(catalog['resources']), 3)
        self.assertEqual(catalog['fileSizes'][NEW[-32:]], 321)
        self.assertEqual(shard['1'][2], [[100, 3]])
        self.assertEqual(shard['3'][3], changes[3])
        self.assertEqual(len(shard['3'][4]), 2)
        self.assertEqual(shard['1'][5]['1']['before']['build'], 11)
        self.assertEqual(shard['6'][4], [])
        self.assertEqual((site / 'icons/x.png').read_bytes(), b'fixture')

        with (patch('history_assets.iter_fleet', side_effect=fleet_engine) as engine,
              patch.object(export, 'urlopen', side_effect=AssertionError('Unexpected download'))):
            export.build((PATCHES, changes, files, {8: 'old'}), state, site, self.root,
                         self.root / 'icons.zip', self.root / 'cache/icons', offline=True, batch_size=2)
        engine.assert_called_once()
        self.assertEqual(engine.call_args.args[2], {tid: {} for tid in (1, 2, 3, 4, 6)})
        self.assertEqual(state['assets']['pending'], 0)
        shard = history.read_script(site / 'data/0.js', 'window.parts[0]')
        self.assertEqual(shard['6'][3:5], [[], []])
        self.assertEqual(shard['6'][5]['1'], fleet_report(11, 12))
        for tid in ('5', '8'):
            self.assertEqual(len(shard[tid]), 5)

        # A bootstrap site must stay empty even with a warm report cache.
        def rebuild(timeline, **options):
            export.build(timeline, state, site, self.root, self.root / 'icons.zip',
                         self.root / 'cache/icons', offline=True, **options)
            return history.read_script(site / 'data/0.js', 'window.parts[0]')

        from fleet_archive import FleetArchive
        archive = self.root / 'archive'
        initial = FleetArchive(archive)
        old = dict(fleet_report(10, 12), status='not_applicable')
        old['after']['present'] = False
        initial.append(PATCHES[0], {1: old, 99: old})
        initial.publish(PATCHES[:1], PATCHES[1])
        timeline = (PATCHES, changes, files, {8: 'old'})
        with patch('history_assets.iter_fleet', side_effect=AssertionError('Unexpected backfill')):
            self.assertEqual(len(rebuild(timeline, max_types=0)['6']), 5)
            shard = rebuild(timeline, archive=archive)
            self.assertEqual(shard['99'][5], {'0': old})
            self.assertEqual(shard['1'][5], {'0': old})
            self.assertEqual(shard['1'][2], [[100, 3]])
            self.assertEqual(shard['3'][3], changes[3])
            self.assertEqual(len(shard['6']), 5)

        new = ['2020-01-03', 12, 13, 'third']
        changes[3].append([2, '图标', 'iconID', '25', '26', 'cid'])
        def success(before, after, batch, *args, **kwargs):
            reports = {tid: dict(fleet_report(before, after), status='partial') for tid in batch}
            for report in reports.values():
                report['after']['present'] = True
            yield reports

        with patch('history_assets.iter_fleet', side_effect=success) as engine:
            shard = rebuild((PATCHES + [new], changes, files, {}), archive=archive,
                            max_pairs=0, max_types=0)
            engine.assert_called_once()
            self.assertEqual(set(engine.call_args.args[2]), {1, 2, 3, 4, 6})
            self.assertEqual(state['assets']['partial'], 5)
            self.assertEqual(set(shard['1'][5]), {'0', '2'})
            self.assertEqual(set(shard['6'][5]), {'2'})
            self.assertEqual(FleetArchive(archive).completed_ids(), [PATCHES[0], new])

    def test_cli_fleet_trigger_across_shards_and_icons_only(self):
        data = self.root / 'data'
        data.mkdir()
        items = [[tid, '', '', cat, 1, None, 0, 0] for tid, cat in [(1, 6), (2, 9), (3, -1), (501, 6)]]
        history.write_script(data / 'catalog.js', 'window.archive', dict(items=items, patches=PATCHES, resources=[]))
        rows = {tid: ['', {}, [], [[int(tid != 1), '', 'iconID', '7', '8', '']], []] for tid in (1, 2, 3)}
        history.write_script(data / '0.js', 'window.parts[0]', rows)
        history.write_script(data / '1.js', 'window.parts[1]', {501: ['', {}, [], [], []]})
        argv = ['collect_history.py', '--site', str(self.root), '--cache', str(self.root), '--offline']
        with (patch('sys.argv', argv + ['--type-id', '501']),
              patch('history_assets.iter_fleet', side_effect=fleet_engine) as engine):
            history.main()
        engine.assert_called_once_with(10, 12, {501: {}}, self.root, offline=True, batch_size=16)
        row = history.read_script(data / '1.js', 'window.parts[1]')['501']
        self.assertEqual(row[5], {'0': fleet_report(10, 12)})
        with (patch('sys.argv', argv + ['--icons-only', '--type-id', '2']),
              patch.object(history, 'run_engine', side_effect=fake_engine) as engine):
            history.main()
        self.assertEqual(set(engine.call_args.args[2]), {2})

    def test_fleet_checkpoint_interrupt_reindex_zero_and_resume(self):
        def fresh():
            return {0: {tid: ['', {}, [], [], []] for tid in range(4)}}

        def interrupted(*args, **kwargs):
            yield next(fleet_engine(*args, **kwargs))
            raise KeyboardInterrupt

        parts = fresh()
        parts[0][0].append({'0': dict(history.unavailable(10, 12, 'legacy'), status='ok')})
        batch = {tid: {} for tid in range(4)}
        history.collect(PATCHES, parts, {0: batch}, self.root, fleet=False, max_types=0)
        with patch('history_assets.iter_fleet', side_effect=interrupted), self.assertRaises(KeyboardInterrupt):
            history.collect(PATCHES, parts, {0: batch}, self.root, offline=True, batch_size=2)
        target, = (self.root / 'reports/fleet').glob('*.gz')
        self.assertEqual(set(history.read_checkpoint(target)), {'0', '1'})
        new = fresh()
        with patch('history_assets.iter_fleet', side_effect=fleet_engine) as engine:
            stats = history.collect(PATCHES[::-1], new, {1: batch}, self.root, max_pairs=0)
            engine.assert_not_called()
            self.assertEqual(stats, dict(reused=2, pending=2, unavailable=2))
            self.assertEqual(new[0][0][5]['1'], fleet_report(10, 12))
            stats = history.collect(PATCHES[::-1], new, {1: batch}, self.root, offline=True, batch_size=1)
            engine.assert_called_once_with(10, 12, {2: {}, 3: {}}, self.root, offline=True, batch_size=1)
            self.assertEqual(stats, dict(pairs=1, attempted=2, reused=2, pending=0, unavailable=4))

    def test_fleet_default_budget_and_zero_types(self):
        parts = {0: {tid: ['', {}, [], [], []] for tid in range(130)}}
        pairs = dict.fromkeys([0, 1], {tid: {} for tid in parts[0]})
        with patch('history_assets.iter_fleet', side_effect=fleet_engine) as engine:
            stats = history.collect(PATCHES, parts, pairs, self.root, offline=True)
            self.assertEqual(stats['attempted'], 128)
            self.assertEqual(stats['pending'], 132)
            self.assertEqual(engine.call_args.args[:2], (11, 12))
            again = history.collect(PATCHES, parts, pairs, self.root, max_types=0)
            self.assertEqual(again['reused'], 128)
            self.assertEqual(again['pending'], 132)
            engine.assert_called_once()

    def test_graphic_history_and_visibility(self):
        events = [[1, '', '收录状态', '未收录', '已收录', ''],
                  [3, '', 'graphicID', '7', '9', ''], [5, '', '收录状态', '已收录', '未收录', '']]
        files = {path: [[i, OLD, NEW, ''] for i in range(6)] for path in ('a', 'b', 'c')}
        sources = ({(7, False): {'a'}, (9, False): {'b'}, (10, False): {'c'}}, {})
        links = export.icon_links({'graphicID': 10}, events, False, sources, files)
        self.assertEqual(links, {'a': {1, 2, 3}, 'b': {3, 4}})

    def test_fleet_graphic_switch_with_new_icon_in_same_patch(self):
        events = [[196, '', 'graphicID', '22317', '22325', 'cid-478']]
        detail = ['', {}, [], events, [[0]]]
        resources = [['ship/icons/22325_64.png', [[196, '', NEW, 'cid-2704']]]]
        parts = {99: {49713: detail}}
        items = {49713: [49713, '', '', 6, 1, None, 0, 0]}
        self.assertEqual(history.discover(parts, items, resources), {196: {49713: {}}})
        self.assertEqual(history.discover(parts, items, resources, fleet=False), {})
        self.assertEqual(history.icon_candidates(detail, resources, False, fleet=True)[196]['new'], NEW)
        resources[0][1][0][1] = NEW
        self.assertIn(196, history.discover(parts, items, resources))

    def test_fleet_graphic_switch_requires_positive_ids_and_visible_destination(self):
        def candidates(old='7', new='9', path='9_64.png', index=1, key=NEW, links=None, listed=False):
            events = [[1, '', 'graphicID', old, new, '']]
            if listed:
                events.append([1, '', '收录状态', '未收录', '已收录', ''])
            detail = ['', {}, [], events, [[0]] if links is None else links]
            resources = [[path, [[index, '', key, '']]]]
            return history.icon_candidates(detail, resources, False, fleet=True)

        for args in (dict(old=''), dict(old='None'), dict(old='0'), dict(old='9'), dict(new=''),
                     dict(new='0', path='0_64.png'), dict(path='7_64.png'), dict(path='19_64.png'),
                     dict(path='9_64_bp.png'), dict(index=2), dict(key='bad'), dict(key=''),
                     dict(links=[]), dict(links=[[0, []]]), dict(listed=True)):
            with self.subTest(args=args):
                self.assertEqual(candidates(**args), {})

    def test_initial_unknown_unchanged_and_hidden(self):
        entries = [[0, '', NEW, ''], [1, OLD, 'ab' + OLD[2:], ''], [2, OLD, NEW, '']]
        detail = ['', {}, [], [[0, '', 'iconID', '', '25', '']], [[0, [0, 1]], [1]]]
        resources = [['icons/7_64.png', entries], ['unused.dds', entries]]
        self.assertEqual(history.icon_candidates(detail, resources, False), {})

    def test_resume_reindex_retry_and_budget(self):
        parts = {0: {tid: ['', {}, [], [], []] for tid in (1, 2)}}
        pairs = {0: {1: HINT}, 1: {1: HINT, 2: HINT}}
        with patch.object(history, 'run_engine', side_effect=fake_engine) as engine:
            stats = history.collect(PATCHES, parts, pairs, self.root, fleet=False, offline=True, max_types=1)
            self.assertEqual(stats['pending'], 2)
            self.assertEqual(len(parts[0][2]), 5)
            self.assertEqual(engine.call_args.args[:2], (11, 12))
            history.collect(PATCHES, parts, pairs, self.root, fleet=False, offline=True, max_pairs=2)
            self.assertEqual(engine.call_count, 3)
            self.assertEqual(parts[0][1][5]['0']['before']['build'], 10)
            self.assertEqual(parts[0][1][5]['1']['before']['build'], 11)
            fresh = {0: {1: ['', {}, [], [], []]}}
            stats = history.collect(PATCHES[::-1], fresh, {0: {1: HINT}}, self.root, fleet=False, offline=True)
            self.assertEqual(stats['reused'], 1)
            self.assertEqual(fresh[0][1][5]['0']['before']['build'], 11)
            history.collect(PATCHES, parts, pairs, self.root, fleet=False, offline=True, retry_failed=True)
            self.assertEqual(engine.call_count, 4)
            self.assertEqual(set(engine.call_args.args[2]), {1, 2})

    def test_missing_parser_does_not_poison_cache(self):
        parts = {0: {1: ['', {}, [], [], []]}}
        result = history.unavailable(10, 12, 'Build 10: ModuleNotFoundError: missing parser')
        with patch.object(history, 'run_engine', return_value={1: result}), self.assertRaises(ImportError):
            history.collect(PATCHES, parts, {0: {1: HINT}}, self.root, fleet=False, offline=True)
        self.assertFalse(list(self.root.rglob('*.gz')))
        self.assertEqual(len(parts[0][1]), 5)

    def test_partial_retry_and_complete_site_survive_weaker_cache(self):
        report = history.unavailable(10, 12, 'incomplete')
        report['status'] = 'partial'
        parts = {0: {1: ['', {}, [], [], [], {'0': report}]}}
        pairs = {0: {1: HINT}}
        with patch.object(history, 'run_engine', side_effect=fake_engine):
            stats = history.collect(PATCHES, parts, pairs, self.root, fleet=False, retry_failed=True, offline=True)
            self.assertEqual(stats['partial'], 1)
            report['status'] = 'ok'
            stats = history.collect(PATCHES, parts, pairs, self.root, fleet=False, retry_failed=True, offline=True)
            self.assertEqual(stats['ok'], 1)
            self.assertEqual(stats.get('attempted', 0), 0)

    def test_legacy_conversion_keeps_only_matching_png(self):
        entries = [[0, OLD, NEW, 'cid']]
        catalog = dict(pathBuild=12, resources=[[p, entries] for p in
                       ['model.dds', 'icons/7_64.png', 'icons/8_64.png', 'icons/7_64_bp.png']])
        parts = {0: {tid: ['', {'graphicID': 7}, [], [], [[0], [1], [2], [3]]] for tid in [1, 2]}}
        items = {1: [1, '', '', 6], 2: [2, '', '', 9]}
        history.strip_legacy(catalog, parts, items)
        self.assertIsNone(catalog['pathBuild'])
        self.assertEqual([r[0] for r in catalog['resources']], ['icons/7_64.png', 'icons/7_64_bp.png'])
        self.assertEqual(parts[0][1][4], [[0]])
        self.assertEqual(parts[0][2][4], [[1]])

    def test_refresh_obeys_budget_and_preserves_ok_on_failure(self):
        original = dict(history.unavailable(10, 12, 'old'), status='ok')
        parts = {0: {tid: ['', {}, [], [], [], {'0': original}] for tid in [1, 2]}}
        pairs = {0: {1: HINT, 2: HINT}}
        history.collect(PATCHES, parts, pairs, self.root, fleet=False, max_pairs=0)
        target, = (self.root / 'reports').glob('*.gz')
        snapshot = history.read_checkpoint(target)
        with patch.object(history, 'run_engine') as engine:
            history.collect(PATCHES, parts, pairs, self.root, fleet=False, retry_failed=True)
            engine.assert_not_called()
            engine.return_value = {1: dict(original, warnings=['new'])}
            stats = history.collect(PATCHES, parts, pairs, self.root, fleet=False, refresh=True, max_types=1)
            self.assertEqual(stats['deferred'], 1)
            self.assertEqual(engine.call_args.args[2], {1: HINT})
            self.assertEqual(parts[0][1][5]['0']['warnings'], ['new'])
            refreshed = history.read_checkpoint(target)
            self.assertEqual(refreshed['1'][1], parts[0][1][5]['0'])
            self.assertEqual(refreshed['2'], snapshot['2'])
            for status in ('partial', 'unavailable'):
                engine.return_value = {1: dict(original, status=status)}
                stats = history.collect(PATCHES, parts, {0: {1: HINT}}, self.root, fleet=False, refresh=True)
                self.assertEqual(stats['retained'], 1)
                self.assertEqual(history.read_checkpoint(target), refreshed)
                self.assertEqual(parts[0][1][5]['0'], refreshed['1'][1])

    def test_manual_rebuild_with_unchanged_inputs(self):
        state = dict(build=12, inputs=dict(tranquility='t', release='tag', sde='s', icons='i'))
        self.assertEqual(set(update.packages(state)), {'dogma', 'icons', 'official'})
        argv = ['update.py', '--site-url', 'https://example.invalid', '--plan', str(self.root / 'plan')]
        for event, changed in [('schedule', 'false'), ('workflow_dispatch', 'true')]:
            output = self.root / event
            with (patch('sys.argv', argv), patch.object(update, 'published', return_value=state),
                  patch.object(update, 'plan', return_value=(state, {})),
                  patch.dict(os.environ, GITHUB_EVENT_NAME=event, GITHUB_OUTPUT=str(output))):
                update.main()
            self.assertIn(f'changed={changed}', output.read_text().splitlines())


if __name__ == '__main__':
    unittest.main()
