"""Offline daily planning, archive handoff and Pages recovery tests."""
import io
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import update


class FleetWorkflowTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.archive = self.root / 'data'
        self.site = self.root / 'site'
        self.cache = self.root / 'cache'
        self.plan = self.root / 'plan.json'
        self.output = self.root / 'output'
        self.patches = [['2020-01-01', 10, 11, 'one'], ['2020-01-02', 11, 12, 'two']]
        self.state = dict(build=12, revision='abc', inputs=dict(
            tranquility='t', release='tag', sde='s', icons='i'))
        (self.archive / 'current').mkdir(parents=True)
        (self.archive / 'current/ships.json.gz').write_bytes(b'snapshot')
        self.manifest = self.archive / 'manifest.json'
        self.manifest.write_text('first')
        self.store = Mock(watermark=self.patches[0])
        self.store.completed_ids.return_value = self.patches[:1]
        module = SimpleNamespace(FleetArchive=Mock(return_value=self.store))
        self.enterContext(patch.dict(sys.modules, fleet_archive=module))
        self.enterContext(patch.dict(os.environ, GITHUB_ACTIONS='true', GITHUB_OUTPUT=str(self.output)))
        self.upstream = self.enterContext(patch.object(update, 'plan', side_effect=lambda: (
            dict(self.state, inputs=self.state['inputs'].copy()), {})))

    def run_cli(self, *args):
        with patch('sys.argv', ['update.py', *map(str, args)]):
            update.main()

    def scheduled(self, previous, event='schedule'):
        self.output.write_text('')
        with (patch.object(update, 'published', return_value=previous),
              patch.dict(os.environ, GITHUB_EVENT_NAME=event)):
            self.run_cli('--site-url', 'https://example.invalid', '--plan', self.plan,
                         '--archive', self.archive)
        return dict(line.split('=', 1) for line in self.output.read_text().splitlines())['changed']

    def build(self, export):
        with (patch.object(update, 'history', return_value=(self.patches,)),
              patch.object(update, 'prepare'), patch.object(update.export, 'build', side_effect=export)):
            self.run_cli('--archive', self.archive, '--plan', self.plan, '--output', self.site,
                         '--cache', self.cache)

    def test_no_automatic_backfill_or_manual_empty_build(self):
        self.assertEqual(self.scheduled(None), 'true')
        state = json.loads(self.plan.read_bytes())[0]
        state['assets'] = {'pending': 500, 'partial': 20}
        for event in ('schedule', 'workflow_dispatch'):
            self.assertEqual(self.scheduled(state, event), 'false')
        self.state['inputs']['tranquility'] = 'new'
        self.assertEqual(self.scheduled(state), 'true')

    def test_failed_deploy_rebuilds_from_committed_archive(self):
        self.scheduled(None)
        old = dict(json.loads(self.plan.read_bytes())[0], lastDate=self.patches[0][0], comparisons=1)
        self.state['inputs']['tranquility'] = 'new'
        self.assertEqual(self.scheduled(old), 'true')

        def advance(timeline, state, output, *args, **options):
            self.assertEqual(options, dict(archive=self.archive, asset_cache=self.cache / 'assets'))
            output.mkdir()
            self.manifest.write_text('second')
            self.store.watermark = self.patches[-1]  # No ship trigger on this patch.

        self.build(advance)
        published = json.loads((self.site / 'history-version.json').read_bytes())
        self.assertEqual(published['inputs']['watermark'], self.patches[-1])
        self.assertNotEqual(published['inputs']['archive'], old['inputs']['archive'])
        self.assertEqual(self.scheduled(old, 'workflow_dispatch'), 'true')
        self.assertEqual(self.scheduled(published), 'false')
        self.manifest.write_text('repacked')
        self.assertEqual(self.scheduled(published), 'true')
        self.store.watermark = self.patches[0]
        with self.assertRaisesRegex(ValueError, 'behind Pages'):
            self.scheduled(published)

    def test_no_online_initialization(self):
        with patch('sys.stderr', io.StringIO()), self.assertRaises(SystemExit):
            self.run_cli('--max-types', 0)
        self.store.verify.side_effect = ValueError('corrupt')
        with self.assertRaisesRegex(ValueError, 'corrupt'):
            self.scheduled(None)
        self.store.verify.side_effect = None
        self.store.completed_ids.return_value = []
        with self.assertRaisesRegex(ValueError, 'Empty'):
            self.scheduled(None)
        self.manifest.unlink()
        with self.assertRaisesRegex(ValueError, 'Missing'):
            self.scheduled(None)
        self.upstream.assert_not_called()

    def test_archive_drift_and_incomplete_generation_fail_closed(self):
        self.scheduled(None)
        self.manifest.write_text('changed')
        with self.assertRaisesRegex(ValueError, 'changed since planning'):
            self.build(None)
        self.scheduled(None)
        with self.assertRaisesRegex(ValueError, 'Incomplete daily archive'):
            self.build(None)
        self.patches.pop(0)
        with self.assertRaisesRegex(ValueError, 'watermark missing'):
            self.build(None)
        self.assertFalse((self.site / 'history-version.json').exists())

    def test_local_bootstrap_has_zero_budget(self):
        with (patch.dict(os.environ, GITHUB_ACTIONS='false'),
              patch.object(update, 'history', return_value=(self.patches,)),
              patch.object(update, 'prepare'),
              patch.object(update.export, 'build', side_effect=lambda *a, **kw: self.site.mkdir()) as build):
            self.run_cli('--max-types', 0, '--output', self.site, '--cache', self.cache)
        self.assertNotIn('archive', build.call_args.kwargs)
        self.assertEqual(build.call_args.kwargs['max_types'], 0)
        self.store.verify.assert_not_called()

    def test_workflow_limits_write_and_checks_deployment_head(self):
        workflow = (update.ROOT / '.github/workflows/hobo-history.yml').read_text()
        build, rest = workflow.split('\n  persist:')
        persist, publish = rest.split('\n  publish:')
        self.assertIn("github.ref_type == 'branch'", build)
        self.assertIn('github.ref_name == github.event.repository.default_branch', build)
        self.assertEqual(build.count('--archive data'), 2)
        self.assertNotIn('contents: write', build + publish)
        self.assertIn('contents: write', persist)
        self.assertIn('git diff --cached --quiet -- data/', build)
        self.assertIn('git commit -m "Update fleet archive" -- data/', persist)
        self.assertIn('git push origin "HEAD:refs/heads/$BRANCH"', persist)
        self.assertNotIn('--force', workflow)
        self.assertIn("needs.persist.result == 'success'", publish)
        self.assertIn('needs.persist.outputs.sha || needs.build.outputs.base', publish)
        self.assertLess(publish.index('gh api'), publish.index('actions/deploy-pages'))


class DailyResumeTests(unittest.TestCase):
    def test_interruption_reuses_batches_and_only_advances_after_validation(self):
        from fleet_archive import FleetArchive

        old = ['2020-01-01', 10, 11, 'old']
        fresh = ['2021-01-01', 11, 12, 'fresh']
        last = ['2021-01-02', 12, 13, 'no-icon']
        roster = {1: {}, 2: {}}

        def report(patch):
            return dict(fleet=True, status='ok', files=[], warnings=[],
                        before=dict(build=patch[1], verified=True, present=True),
                        after=dict(build=patch[2], verified=True, present=True))

        with TemporaryDirectory() as tmp:
            archive = Path(tmp) / 'data'
            store = FleetArchive(archive)
            store.append(old, {1: report(old)})
            store.publish([old], old)
            calls = []

            def batches(before, after, batch, *args, **kwargs):
                calls.append((before, after, list(batch)))
                for tid in batch:
                    yield {tid: report(fresh)}
                    if len(calls) == 1:
                        raise InterruptedError

            def run():
                parts = {0: {tid: ['', {}, [], [], []] for tid in roster}}
                update.export.daily_fleet(archive, [old, fresh, last], {0: roster, 1: roster},
                                          parts, roster, Path(tmp) / 'assets', batch_size=1)

            with patch('history_assets.iter_fleet', side_effect=batches):
                with self.assertRaises(InterruptedError):
                    run()
                self.assertEqual(update.archive_inputs(archive)['watermark'], old)
                run()
                run()
            self.assertEqual(calls, [(11, 12, [1, 2]), (11, 12, [2])])
            self.assertEqual(update.archive_inputs(archive)['watermark'], last)
            self.assertEqual(list(FleetArchive(archive).iter_reports()),
                             [(fresh, {1: report(fresh), 2: report(fresh)}), (old, {1: report(old)})])


if __name__ == '__main__':
    unittest.main()
