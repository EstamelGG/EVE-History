"""Offline build-pair tests with synthetic CCP indices and parser boundaries."""
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch
from urllib.error import HTTPError

import history_assets as engine
from historical_dna import HistoricalGraphics


ICON = 'res:/icons/123_64.png'
BLUEPRINT = 'res:/icons/123_64_bp.png'
HULL = 'res:/sof/example.black'
MODEL = 'res:/geometry.gr2'
TYPES = 'res:/staticdata/types.fsdbinary'
DNA = dict(hull='ship', faction='navy', race='race', materialSetID=None)
PROTECTED = b'This Binary Index is protected.\n'


def key(data):
    return '01/0123456789abcdef_' + hashlib.md5(data).hexdigest()


def line(path, data):
    return f'{path},{key(data)},{key(data)[-32:]},{len(data)},123\n'.encode()


class PairTests(unittest.TestCase):
    def setUp(self):
        self.cache = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.urls = {}
        self.hint = dict(graphicID=999, path=ICON, old=key(b'old hint'),
                         new=key(b'new hint'), iconIDChange=True)
        self.records = {}
        for build in (1, 2):
            self.records[build] = dict(present=True, graphicID=123, iconPath=ICON, iconID=None,
                                       dna=DNA, warnings=[])
            self.build(build)
        self.get = self.enterContext(patch.object(engine, '_download',
                                                  side_effect=lambda url, limit, *args: self.urls[url]))
        self.graphics = Mock(side_effect=self.resolver)
        self.sof = Mock(side_effect=self.parse)
        self.enterContext(patch.dict(sys.modules, {
            'historical_dna': SimpleNamespace(HistoricalGraphics=self.graphics),
            'sof_black': SimpleNamespace(collect_sof=self.sof),
        }))

    def build(self, build, *, icon=None, hull=None):
        tag = str(build).encode()
        rows = {TYPES: tag, ICON: icon or b'icon' + tag, BLUEPRINT: b'bp' + tag,
                HULL: hull or b'hull' + tag, MODEL: b'model',
                f'res:/texture{build}.dds': b'texture' + tag}
        index = b''.join(line(name, data) for name, data in rows.items())
        self.urls[f'{engine._BIN}eveonline_{build}.txt'] = line('app:/resfileindex.txt', index)
        self.urls[engine._BIN + key(index)] = index
        # Only static tables and BLACK files may ever reach the resource CDN.
        for name in (TYPES, HULL):
            self.urls[engine._RES + key(rows[name])] = rows[name]

    def resolver(self, read_app, *, shared_tables):
        number = int(read_app('types.fsdbinary'))

        def resolve(tid):
            if tid == 13:
                raise ValueError('bad type record')
            return self.records[number]

        return SimpleNamespace(resolve=resolve, resolve_graphic=lambda _: self.records[number])

    def parse(self, dna, read_resource):
        tag = read_resource(HULL)[-1:].decode()
        assets = {HULL: 'hull', MODEL.upper(): 'hull.geometry',
                  f'res:/texture{tag}.dds': 'hull.opaque'}
        return dict(assets=assets, warnings=[], complete=True)

    def collect(self, *, offline=False):
        return engine.collect_pair(1, 2, {7: self.hint}, self.cache, offline=offline)[7]

    def test_pair_reuses_builds_and_dna_and_keeps_each_builds_keys(self):
        reports = engine.collect_pair(1, 2, {7: self.hint, 8: self.hint}, self.cache)
        self.assertEqual(reports[7], reports[8])
        self.assertEqual((self.graphics.call_count, self.sof.call_count), (2, 2))
        report = reports[7]
        self.assertEqual(report['status'], 'ok')
        self.assertEqual(report['warnings'], [])
        self.assertEqual(report['before'], dict(build=1, graphicID=123, iconID=None,
                         icon=key(b'icon1'), iconPath=ICON, iconBytes=5, verified=True,
                         dna='ship:navy:race', materialSetID=None))
        self.assertEqual(report['after']['icon'], key(b'icon2'))
        files = {name: row for name, *row in report['files']}
        self.assertEqual(files[MODEL], [key(b'model'), key(b'model'), 5, 5, 'hull.geometry'])
        self.assertEqual(files[HULL], [key(b'hull1'), key(b'hull2'), 5, 5, 'hull'])
        self.assertEqual(files['res:/texture1.dds'], [key(b'texture1'), None, 8, None, 'hull.opaque'])
        self.assertEqual(files['res:/texture2.dds'], [None, key(b'texture2'), None, 8, 'hull.opaque'])
        self.assertEqual(self.get.call_count, 8)
        self.get.reset_mock()
        self.assertEqual(self.collect(offline=True), report)
        self.get.assert_not_called()

    def test_same_black_inputs_reuse_parse_but_recheck_index(self):
        self.build(2, hull=b'hull1')
        report = self.collect()
        self.sof.assert_called_once()
        self.assertEqual(report['status'], 'partial')
        self.assertIn('Asset missing from resource index', ' '.join(report['warnings']))
        self.assertIn('unconfirmed', ' '.join(report['warnings']))

    def test_unchanged_verified_icon_skips_black_even_with_wrong_patch_hint(self):
        self.build(2, icon=b'icon1')
        self.assertEqual(self.collect()['status'], 'not_applicable')
        self.sof.assert_not_called()

    def fleet(self, **kwargs):
        return engine.collect_pair(1, 2, {7: self.hint}, self.cache, fleet=True, **kwargs)[7]

    def test_fleet_batches_reuse_both_builds_and_resume_offline(self):
        self.build(2, icon=b'icon1')
        batches = list(engine.iter_fleet(1, 2, dict.fromkeys([7, 8, 9]), self.cache, batch_size=2))
        self.assertEqual([list(batch) for batch in batches], [[7, 8], [9]])
        self.assertEqual((self.graphics.call_count, self.sof.call_count), (2, 2))
        report = batches[0][7]
        self.assertTrue(report['fleet'])
        self.assertEqual(report['status'], 'ok')
        self.assertEqual(report['before']['icon'], report['after']['icon'])
        self.assertTrue(any(a != b for _, a, b, *_ in report['files']))
        self.get.reset_mock()
        self.assertEqual(self.fleet(offline=True), report)
        self.get.assert_not_called()
        self.assertEqual(list(engine.iter_fleet(1, 2, {}, self.cache)), [])
        with self.assertRaises(ValueError):
            list(engine.iter_fleet(1, 2, {7: {}}, self.cache, batch_size=0))

    def test_fleet_no_icon_or_sof(self):
        for row in self.records.values():
            row.update(iconPath=None)
        report = self.fleet()
        self.assertEqual(report['status'], 'ok')
        self.assertIsNone(report['before']['icon'])
        self.assertTrue(report['files'])
        self.records[1].update(dna=None)
        self.assertEqual(self.fleet()['status'], 'partial')
        self.records[2].update(dna=None)
        self.assertEqual(self.fleet()['status'], 'not_applicable')

    def test_fleet_absent_vs_unknown_and_no_hint_fallback(self):
        self.records[1] = dict(present=False, warnings=['no record'])
        report = self.fleet()
        self.assertIs(report['before']['present'], False)
        self.assertIs(report['after']['present'], True)
        self.assertEqual(report['status'], 'ok')
        self.assertTrue(report['files'])
        self.assertTrue(all(a is None for _, a, *_ in report['files']))
        self.records[2] = self.records[1]
        self.assertEqual(self.fleet()['status'], 'not_applicable')
        report = engine.collect_pair(1, 2, {13: self.hint}, self.cache, fleet=True)[13]
        self.assertEqual(report['status'], 'unavailable')
        self.assertTrue(report['fleet'])
        for side in ('before', 'after'):
            for field in ('present', 'graphicID', 'icon', 'dna'):
                self.assertIsNone(report[side][field])

    def test_fleet_one_missing_build_preserves_dependencies(self):
        del self.urls[engine._BIN + 'eveonline_1.txt']
        report = self.fleet()
        self.assertEqual(report['status'], 'partial')
        self.assertIsNone(report['before']['present'])
        self.assertTrue(report['files'])
        self.assertIn('unconfirmed', ' '.join(report['warnings']))

    def test_stream_requires_a_loadable_build_even_offline(self):
        with self.assertRaisesRegex(engine.FleetInterrupted, 'Build 1'):
            next(engine.iter_fleet(1, 2, dict.fromkeys(range(589)), self.cache, offline=True))
        self.get.assert_not_called()
        self.get.side_effect = HTTPError('test', 404, 'Missing manifest', {}, None)
        with self.assertRaisesRegex(engine.FleetInterrupted, '404'):
            next(engine.iter_fleet(1, 2, dict.fromkeys(range(589)), self.cache))
        self.get.assert_called_once()

    def test_protected_build_interrupts_before_reports_and_is_not_saved(self):
        self.get.return_value = PROTECTED
        self.get.side_effect = None
        stream = engine.iter_fleet(1203324, 2, dict.fromkeys(range(589)), self.cache)
        with self.assertRaisesRegex(engine.ProtectedBinaryIndex, 'Build 1203324: This Binary Index is protected') as error:
            next(stream)
        self.assertIsInstance(error.exception, engine.FleetInterrupted)
        self.assertEqual(error.exception.build, 1203324)
        self.get.assert_called_once()
        self.assertFalse(list(self.cache.iterdir()))

    def test_protected_manifest_is_not_retried_or_treated_as_corrupt_cache(self):
        store = engine._Cache(self.cache, False)
        self.urls[engine._BIN + 'eveonline_1.txt'] = PROTECTED
        for _ in range(2):
            with self.assertRaises(engine.ProtectedBinaryIndex):
                store.manifest(1)
        self.get.assert_called_once()
        self.get.reset_mock()
        digest = engine._md5(PROTECTED)
        engine._save(store._blob(digest), PROTECTED)
        ref = dict(url=engine._BIN + 'eveonline_1.txt', md5=digest, size=len(PROTECTED))
        engine._save(self.cache / 'urls/eveonline_1.json', json.dumps(ref).encode())
        for offline in (False, True):
            with self.assertRaises(engine.ProtectedBinaryIndex):
                engine._Cache(self.cache, offline).manifest(1)
        self.get.assert_not_called()

    def test_lazy_table_failure_stops_before_checkpoint_but_bad_record_does_not(self):
        def resolve(tid):
            if tid == 13:
                raise ValueError('one bad row')
            graphics._tables['graphicids'] = None, 'table unavailable'
            return self.records[1]

        graphics = SimpleNamespace(resolve=resolve, _tables={})
        self.graphics.side_effect = lambda *a, **kw: graphics
        batches = engine.iter_fleet(1, 2, {13: {}, 7: {}, 8: {}}, self.cache, batch_size=1)
        self.assertEqual(next(batches)[13]['status'], 'unavailable')
        with self.assertRaisesRegex(engine.FleetInterrupted, 'graphicids: table unavailable'):
            next(batches)

    def test_real_type_loader_404_stops_without_falling_back(self):
        self.graphics.side_effect = HistoricalGraphics
        url = engine._RES + key(b'1')

        def download(name, *args):
            if name == url:
                raise HTTPError(name, 404, 'No type table', {}, None)
            return self.urls[name]

        self.get.side_effect = download
        with self.assertRaisesRegex(engine.FleetInterrupted, 'Build 1, types: .*404'):
            next(engine.iter_fleet(1, 2, dict.fromkeys(range(589)), self.cache))
        self.assertEqual(self.get.call_args.args[0], url)

    def test_resume_after_timeout_reuses_verified_inputs(self):
        for record in self.records.values():
            record.update(dna=None)
        stream = engine.iter_fleet(1, 2, {7: {}, 8: {}}, self.cache, batch_size=1)
        self.assertEqual(list(next(stream)), [7])
        for record in self.records.values():
            record.update(dna=DNA)
        self.get.side_effect = TimeoutError('timed out')
        with self.assertRaisesRegex(engine.FleetInterrupted, 'timed out'):
            next(stream)
        self.get.reset_mock()
        self.get.side_effect = lambda url, *args: self.urls[url]
        batch, = engine.iter_fleet(1, 2, {8: {}}, self.cache)
        self.assertEqual(batch[8]['status'], 'ok')
        self.assertEqual([c.args[0] for c in self.get.call_args_list],
                         [engine._RES + key(b'hull1'), engine._RES + key(b'hull2')])

    def test_black_404_is_local_and_not_retried(self):
        url = engine._RES + key(b'hull1')

        def download(name, *args):
            if name == url:
                raise HTTPError(name, 404, 'Missing', {}, None)
            return self.urls[name]

        self.get.side_effect = download
        stream = engine.iter_fleet(1, 2, {7: {}, 8: {}}, self.cache, batch_size=1)
        report = next(stream)[7]
        self.assertEqual(report['status'], 'partial')
        self.assertIn('404', ' '.join(report['warnings']))
        self.assertTrue(report['files'])
        self.records[1] = dict(present=False)
        self.assertEqual(next(stream)[8]['status'], 'ok')
        stream.close()
        self.assertEqual(sum(c.args[0] == url for c in self.get.call_args_list), 1)

    def test_black_failure_cannot_be_swallowed_by_parser(self):
        url = engine._RES + key(b'hull1')

        def parse(dna, read):
            try:
                return self.parse(dna, read)
            except OSError:
                return dict(assets={}, warnings=['read failed'], complete=False)

        self.sof.side_effect = parse
        for error in (TimeoutError('timeout'), HTTPError(url, 403, 'Denied', {}, None)):
            def download(name, *args):
                if name == url:
                    raise error
                return self.urls[name]

            self.get.reset_mock()
            self.get.side_effect = download
            with self.assertRaises(engine.FleetInterrupted):
                next(engine.iter_fleet(1, 2, dict.fromkeys(range(589)), self.cache))
            self.assertEqual(self.get.call_args.args[0], url)
            self.assertEqual(sum(c.args[0] == url for c in self.get.call_args_list), 1)

    def test_partial_parse_reused_only_with_all_inputs_read(self):
        self.build(2, hull=b'hull1')

        def parse(dna, read):
            read(HULL)
            return dict(assets={HULL: 'hull'}, warnings=['unsupported field'], complete=False)

        self.sof.side_effect = parse
        self.assertEqual(self.fleet()['status'], 'partial')
        self.sof.assert_called_once()

    def test_fleet_failed_digest_requested_once_across_builds_and_dna(self):
        self.build(2, hull=b'hull1')
        url = engine._RES + key(b'hull1')
        del self.urls[url]
        stream = engine.iter_fleet(1, 2, {7: {}, 8: {}}, self.cache, batch_size=1)
        self.assertEqual(next(stream)[7]['status'], 'partial')
        self.records[1]['dna'] = dict(DNA, hull='different')
        self.assertEqual(next(stream)[8]['status'], 'partial')
        stream.close()
        self.assertEqual(sum(call.args[0] == url for call in self.get.call_args_list), 1)

    def test_explicit_icons_with_no_default_appearance_skip_black(self):
        for row in self.records.values():
            row.update(graphicID=None, iconID=0, dna=None)
        report = self.collect()
        self.assertTrue(report['before']['verified'])
        self.assertEqual(report['status'], 'not_applicable')
        self.sof.assert_not_called()

    def test_path_change_alone_triggers_comparison(self):
        self.build(2, icon=b'bp1')
        self.records[1].update(iconPath=BLUEPRINT, iconID=0)
        report = self.collect()
        self.assertEqual(report['status'], 'ok')
        self.assertEqual(report['before']['iconID'], 0)
        self.assertEqual(report['before']['icon'], report['after']['icon'])
        self.assertIn('Icon path changed', ' '.join(report['warnings']))

    def test_blueprint_cannot_be_verified_by_normal_icon(self):
        self.hint['path'] = BLUEPRINT
        report = self.collect()
        self.assertEqual(report['status'], 'partial')
        self.assertFalse(report['before']['verified'])
        self.assertEqual(report['before']['icon'], key(b'bp1'))
        self.assertEqual(report['before']['iconPath'], BLUEPRINT)
        self.assertIn('Blueprint', ' '.join(report['warnings']))

    def test_material_warning_is_partial_even_when_black_is_complete(self):
        self.records[2].update(dna=dict(DNA, materialSetID=4), warnings=['missing material mapping'])
        report = self.collect()
        self.assertEqual(report['status'], 'partial')
        self.assertEqual(report['after']['materialSetID'], 4)
        self.assertTrue(report['after']['verified'])
        self.assertIn('Build 2: missing material mapping', report['warnings'])

    def test_error_isolated_to_one_type_and_graphic_hint_is_unverified(self):
        reports = engine.collect_pair(1, 2, {13: self.hint, 7: self.hint}, self.cache)
        self.assertEqual(reports[7]['status'], 'ok')
        self.assertEqual(reports[13]['status'], 'partial')
        self.assertFalse(reports[13]['before']['verified'])
        self.assertIn('bad type record', ' '.join(reports[13]['warnings']))

    def test_offline_without_clients_never_claims_a_verified_icon(self):
        report = self.collect(offline=True)
        self.assertEqual(report['status'], 'unavailable')
        self.assertEqual(report['before']['icon'], self.hint['old'])
        for side in ('before', 'after'):
            self.assertFalse(report[side]['verified'])
            for name in ('iconPath', 'iconBytes', 'graphicID', 'dna'):
                self.assertIsNone(report[side][name])
        self.get.assert_not_called()

    def test_timeout_on_one_build_keeps_other_side_and_marks_patch_key(self):
        def download(url, limit):
            if url.endswith('eveonline_1.txt'):
                raise TimeoutError('timed out')
            return self.urls[url]

        self.get.side_effect = download
        report = self.collect()
        self.assertEqual(report['status'], 'partial')
        self.assertEqual(report['before']['icon'], self.hint['old'])
        self.assertFalse(report['before']['verified'])
        self.assertTrue(report['after']['verified'])
        self.assertIn('TimeoutError', ' '.join(report['warnings']))
        self.assertIn('unverified patch icon key', ' '.join(report['warnings']))
        self.assertIn('unconfirmed', ' '.join(report['warnings']))
        self.assertTrue(report['files'])
        self.assertFalse((self.cache / 'urls' / 'eveonline_1.json').exists())

    def test_oversized_manifest_entry_and_invalid_digest_not_fetched(self):
        oversized = line('app:/resfileindex.txt', b'a').replace(b',1,123', b',999999999,123')
        malformed = line('app:/resfileindex.txt', b'a').replace(b'_' + key(b'a')[-32:].encode(),
                                                                 b'_' + b'0' * 32)
        self.urls[engine._BIN + 'eveonline_1.txt'] = oversized
        self.urls[engine._BIN + 'eveonline_2.txt'] = malformed
        self.assertEqual(self.collect()['status'], 'unavailable')
        self.assertEqual(self.get.call_count, 2)
        self.assertFalse(list(self.cache.iterdir()))

    def test_corrupt_download_not_published_and_corrupt_cache_repaired(self):
        url = engine._RES + key(b'hull2')
        digest = url[-32:]
        blob = self.cache / 'md5' / digest[:2] / digest
        self.urls[url] = b'wrong'
        report = self.collect()
        self.assertEqual(report['status'], 'partial')
        self.assertIn('MD5 mismatch', ' '.join(report['warnings']))
        self.assertIn('unconfirmed', ' '.join(report['warnings']))
        self.assertFalse(blob.exists())
        self.urls[url] = b'hull2'
        self.assertEqual(self.collect()['status'], 'ok')
        blob.write_bytes(b'wrong')
        self.assertEqual(self.collect(offline=True)['status'], 'partial')
        self.assertEqual(self.collect()['status'], 'ok')
        self.assertEqual(blob.read_bytes(), b'hull2')

    def test_client_restricts_requests_and_stops_build_on_403(self):
        client = engine._Build(1, engine._Cache(self.cache, False))
        self.get.reset_mock()
        with self.assertRaises(FileNotFoundError):
            client.read_app('missing.static')
        for name in ('../types.fsdbinary', 'types.exe', 'Types.static'):
            with self.assertRaises(ValueError):
                client.read_app(name)
        for name in (ICON, MODEL, 'res:/../x.black', 'https://other/x.black', 'res:/a%2fb.black'):
            with self.assertRaises(ValueError):
                client.read_resource(name)
        self.get.assert_not_called()
        self.get.side_effect = HTTPError('test', 403, 'Forbidden', {}, None)
        with self.assertRaises(HTTPError):
            client.read_resource(HULL)
        with self.assertRaises(PermissionError):
            client.read_app('types.fsdbinary')
        self.get.assert_called_once()


class IndexTests(unittest.TestCase):
    def test_protected_body_bypasses_transport_retries(self):
        url = engine._BIN + 'eveonline_1.txt'
        for payload in (PROTECTED, gzip.compress(PROTECTED), PROTECTED.rstrip(), PROTECTED[:-1] + b'\r\n'):
            with (patch.object(engine, '_read_url', return_value=payload) as read,
                  patch.object(engine.time, 'sleep') as sleep):
                with self.assertRaises(engine.ProtectedBinaryIndex):
                    engine._download(url, engine._MANIFEST_LIMIT)
                read.assert_called_once()
                sleep.assert_not_called()
        with self.assertRaises(engine.ProtectedBinaryIndex):
            engine._manifest(PROTECTED)
        with self.assertRaisesRegex(ValueError, 'Empty app:/ index'):
            engine._manifest(PROTECTED + b'other content')

    def test_transient_backoff_and_exhaustion(self):
        url = engine._BIN + 'eveonline_1.txt'
        with (patch.object(engine, '_read_url') as read, patch.object(engine.time, 'sleep') as sleep):
            read.side_effect = [engine.http.client.RemoteDisconnected(),
                                HTTPError(url, 503, 'Unavailable', {}, None), b'ok']
            self.assertEqual(engine._download(url, 2), b'ok')
            self.assertEqual(sleep.call_args_list, [call(0.5), call(1.0)])
            read.reset_mock()
            read.side_effect = TimeoutError()
            with self.assertRaises(TimeoutError):
                engine._download(url, 2)
            self.assertEqual(read.call_count, 3)

    def test_denials_redirect_and_retry_after_are_not_retried(self):
        url = engine._RES + key(b'ok')
        with (patch.object(engine, '_read_url') as read, patch.object(engine.time, 'sleep') as sleep):
            for code in (302, 401, 403, 404, 429, 503):
                read.reset_mock()
                headers = {'Retry-After': '120'} if code == 503 else {}
                read.side_effect = HTTPError(url, code, 'stop', headers, None)
                with self.assertRaises(HTTPError):
                    engine._download(url, 2)
                read.assert_called_once()
            sleep.assert_not_called()

    def test_only_official_origins_and_paths(self):
        with patch.object(engine, '_read_url') as read:
            for url in ('https://resources.eveonline.com.example/' + key(b'ok'),
                        engine._RES + 'eveonline_1.txt', engine._BIN + '../x',
                        engine._RES + key(b'ok') + '?x', 'http://binaries.eveonline.com/eveonline_1.txt'):
                with self.assertRaises(ValueError):
                    engine._download(url, 2)
            read.assert_not_called()

    def test_serial_connection_reuse_and_close_on_403(self):
        def response(status):
            stream = io.BytesIO(b'data')
            stream.status = status
            stream.will_close = False
            stream.reason = 'Forbidden'
            stream.headers = {}
            return stream

        with (patch.object(engine.urllib.request, 'getproxies', return_value={}),
              patch.object(engine.http.client, 'HTTPSConnection') as connect):
            pool = engine._ResourceConnection()
            conn = connect.return_value
            conn.getresponse.side_effect = [response(200), response(200), response(403)]
            for name in (b'one', b'two'):
                self.assertEqual(engine._download(engine._RES + key(name), 4, pool), b'data')
            with self.assertRaises(HTTPError) as error:
                engine._download(engine._RES + key(b'three'), 4, pool)
            self.assertEqual(error.exception.code, 403)
            connect.assert_called_once()
            conn.close.assert_called_once()
            self.assertIsNone(pool.conn)

    def test_tolerate_unrelated_rows_never_choose_conflicting_entries(self):
        data = (line('res:/a,b.black', b'ok') + line('res:/x//y', b'bad') +
                line('res:/bad', b'bad').replace(b'01/', b'../') +
                line('res:/b', b'1') + line('res:/B', b'2') + line('res:/b', b'1') +
                line(ICON, b'icon') * 2 + b'\xff\n')
        rows = engine._index(data)
        self.assertEqual(set(rows), {'res:/a,b.black', ICON})
        with self.assertRaises(ValueError):
            engine._manifest(line('app:/resfileindex.txt', b'a') +
                             line('app:/resfileindex.txt', b'b'))

    def test_bounded_gzip_and_raw_responses(self):
        with patch.object(engine.urllib.request, 'build_opener') as opener:
            def fetch(payload):
                stream = io.BytesIO(payload)
                stream.status = 200
                opener.return_value.open.return_value = stream
                return engine._download(engine._RES + key(b'data'), 4)

            self.assertEqual(fetch(b'data'), b'data')
            self.assertEqual(fetch(gzip.compress(b'data')), b'data')
            for bad in (b'large', gzip.compress(b'a' * 200000), gzip.compress(b'ok')[:-1],
                        gzip.compress(b'ok') + b'extra'):
                with self.assertRaises(ValueError):
                    fetch(bad)


@unittest.skipUnless(os.environ.get('EVE_HISTORY_ASSETS_CACHE'), 'requires the offline Paladin build cache')
class PaladinTests(unittest.TestCase):
    def test_patch_196_fleet_unchanged_icon_has_changed_resources(self):
        cache = Path(os.environ['EVE_HISTORY_ASSETS_CACHE'])
        with patch.object(engine, '_download') as network:
            report = engine.collect_pair(1431049, 1434771, {23911: {'graphicID': 999}},
                                         cache, offline=True, fleet=True)[23911]
            network.assert_not_called()
        self.assertTrue(report['fleet'])
        self.assertEqual(report['status'], 'ok', report['warnings'])
        for side in ('before', 'after'):
            self.assertIs(report[side]['present'], True)
            self.assertEqual(report[side]['graphicID'], 2932)
            self.assertEqual(report[side]['icon'], 'aa/aacc747e9e7d28be_ff094f7cb38633d6693ff4f9dc9c23d2')
        self.assertEqual(len(report['files']), 18)
        self.assertEqual(sum(a != b for _, a, b, *_ in report['files']), 2)

    def test_patch_196_from_verified_metadata_only(self):
        cache = Path(os.environ['EVE_HISTORY_ASSETS_CACHE'])
        with patch.object(engine, '_download') as network:
            report = engine.collect_pair(1431049, 1434771, {28659: {}}, cache, offline=True)[28659]
            network.assert_not_called()
        self.assertEqual(report['status'], 'ok', report['warnings'])
        for side, size, digest in (('before', 6918, '24c1a9408763470cc09278bad3e01c7d'),
                                   ('after', 7262, '3c53e15da94f030332891c65998423f7')):
            record = report[side]
            self.assertTrue(record['verified'])
            self.assertEqual(record['icon'], '01/014002300d07a22a_' + digest)
            self.assertEqual(record['iconBytes'], size)
            self.assertEqual(record['dna'], 'ab1_t2:carthum:amarr')
        changed = {source for _, a, b, _, _, source in report['files'] if a != b}
        self.assertEqual(changed, {'hull', 'faction', 'generic'})
        geometry, = [row for row in report['files'] if row[-1] == 'hull.geometry']
        self.assertEqual(geometry[1], geometry[2])
        self.assertEqual(geometry[3:5], [183576, 183576])


if __name__ == '__main__':
    unittest.main()
