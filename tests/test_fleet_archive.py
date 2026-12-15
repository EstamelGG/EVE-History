import gzip
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fleet_archive import FleetArchive


P = ['2020-12-01', 10, 12, 'first']
Q = ['2020-12-01', 10, 12, 'second']
R = ['2021-01-20', 70, 81, 'third']
W = ['2021-03-01', 81, 82, 'not-sampled']


def report(p, n):
    def side(build, present):
        return dict(build=build, present=present, verified=present is True,
                    dna=str(n), iconPath=f'res:/icons/{n}.png')
    return dict(fleet=True, status='partial' if n % 2 else 'ok',
                warnings=[str(n), 'diagnostic', str(n)] if n % 2 else [],
                before=side(p[1], False if n % 2 else True),
                after=side(p[2], None if n % 2 else True),
                files=[['z.black', None, str(n), None, 0, 'source.new'],
                       ['a.dds', str(n), None, 2, None, 'source.old'],
                       ['shared', 'a', 'b', 3, 4, f'source.{n}']])


SAMPLES = [(P, {1: report(P, 1), 3: report(P, 2)}),
           (Q, {2: report(Q, 3), 3: report(Q, 4)}),
           (R, {1: report(R, 5), 3: report(R, 6), 4: report(R, 8)})]


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / 'data'
        self.a = FleetArchive(self.root)

    def files(self):
        return {p.relative_to(self.root).as_posix(): p.read_bytes()
                for p in self.root.rglob('*') if p.is_file()}

    def test_gap_roster_order_sources_and_watermark(self):
        self.assertIsNone(self.a.watermark)
        for p, reports in SAMPLES:
            self.a.append(p, reports)
        self.assertEqual(list(self.a.iter_reports()), SAMPLES[::-1])
        self.a.publish([P, Q, R], W)
        loaded = FleetArchive(self.root)
        self.assertEqual(loaded.watermark, W)
        self.assertEqual(loaded.completed_ids(), [P, Q, R])
        self.assertEqual(list(loaded.iter_reports()), SAMPLES[::-1])
        files = self.files()
        self.assertEqual(set(files), {'manifest.json', 'current/ships.json.gz',
                                      'history/2020.json.gz', 'history/2021.json.gz'})
        current = json.loads(gzip.decompress(files['current/ships.json.gz']))
        self.assertEqual(current['patch'], R)
        self.assertEqual(set(current['ships']), {'1', '3', '4'})
        self.assertNotIn('a.dds', current['ships']['1'][1])
        self.assertTrue(json.loads(gzip.decompress(files['history/2021.json.gz']))[0]['gap'])
        with self.assertRaises(ValueError):
            loaded.publish([P, Q, R], R)

    def test_incremental_identical_to_clean_publish(self):
        for i, (p, reports) in enumerate(SAMPLES):
            a = FleetArchive(self.root)
            a.append(p, dict(reversed(list(reports.items()))))
            a.publish([P, Q, R][:i + 1], p)
        a.publish([P, Q, R], W)
        incremental = self.files()
        self.root = self.root.parent / 'clean'
        a = FleetArchive(self.root)
        for sample in SAMPLES:
            a.append(*sample)
        a.publish([P, Q, R], W)
        self.assertEqual(incremental, self.files())

    def test_reject_gap_duplicate_wrong_build_and_stale_writer(self):
        self.a.append(*SAMPLES[0])
        with self.assertRaises(ValueError):
            self.a.append(*SAMPLES[0])
        with self.assertRaises(ValueError):
            self.a.append(R, SAMPLES[0][1])
        self.a.publish([P], P)
        stale = FleetArchive(self.root)
        saved = self.files()
        self.a.append(*SAMPLES[2])
        with self.assertRaises(ValueError):
            self.a.publish([P, Q, R], W)
        self.assertEqual(self.files(), saved)
        stale.append(*SAMPLES[1])
        stale.publish([P, Q], Q)
        with self.assertRaises(ValueError):
            self.a.publish([P, R], W)

    def test_interrupted_install_recovered_on_reopen_and_resume(self):
        self.a.append(*SAMPLES[0])
        self.a.publish([P], P)
        saved = self.files()
        self.a.append(*SAMPLES[1])
        self.a.append(*SAMPLES[2])
        replace = os.replace

        def interrupt(src, dst):
            if Path(dst).name == 'manifest.json':
                raise KeyboardInterrupt()
            replace(src, dst)

        # Simulate process loss before the exception handler can roll back.
        with patch('fleet_archive.os.replace', interrupt), patch('fleet_archive._recover'):
            with self.assertRaises(KeyboardInterrupt):
                self.a.publish([P, Q, R], W)
        resumed = FleetArchive(self.root)
        self.assertEqual(self.files(), saved)
        self.assertEqual(resumed.completed_ids(), [P])
        for sample in SAMPLES[1:]:
            resumed.append(*sample)
        resumed.publish([P, Q, R], W)
        self.assertEqual(list(resumed.iter_reports()), SAMPLES[::-1])

    def test_damage_rejected(self):
        self.a.append(*SAMPLES[0])
        self.a.publish([P], P)
        for name, raw in self.files().items():
            with self.subTest(name=name):
                path = self.root / name
                path.write_bytes(raw[:-4])
                with self.assertRaises(ValueError):
                    FleetArchive(self.root).verify()
                path.write_bytes(raw)
        self.a.verify()

    def test_unchanged_files_do_not_repeat_and_inputs_are_detached(self):
        r = report(P, 2)
        r['files'] = [['stable', 'key', 'key', 0, 0, 'path']]
        self.a.append(P, {5: r})
        self.a.append(Q, {5: r})
        r['files'].clear()
        self.a.publish([P, Q], Q)
        history = gzip.decompress(self.files()['history/2020.json.gz'])
        self.assertNotIn(b'stable', history)
        self.assertEqual(json.loads(history)[0]['gap'], {})
        self.assertEqual(list(self.a.iter_reports())[1][1][5]['files'][0][0], 'stable')


if __name__ == '__main__':
    unittest.main()
