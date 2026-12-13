"""PR validation must distinguish night deferral from verified fresh evidence."""
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'scripts'))
import album_source_validation as validation


class SourceValidationNightPolicy(unittest.TestCase):
    def test_night_deferral_never_collects_or_checks_stale_snapshot(self):
        runner = Mock()
        out = validation.validate_sources(lambda: False, runner)
        runner.assert_not_called()
        self.assertEqual(out['status'], 'deferred_night_pause')
        self.assertFalse(out['liveValidated'])
        self.assertFalse(out['remoteWrites'])
        self.assertEqual(out['completedStages'], [])

    def test_crossing_night_boundary_after_collection_does_not_check_old_snapshot(self):
        runner = Mock()
        permitted = Mock(side_effect=[True, True, True, False])
        out = validation.validate_sources(permitted, runner)
        self.assertEqual(out['status'], 'deferred_night_pause')
        self.assertEqual(out['deferredBeforeStage'], 'mandatory_source_validation')
        self.assertFalse(out['liveValidated'])
        self.assertEqual(runner.call_count, 3)
        self.assertNotIn('--check', runner.call_args.args[0])

    def test_live_verified_requires_all_four_commands(self):
        runner = Mock()
        out = validation.validate_sources(lambda: True, runner)
        self.assertEqual(out['status'], 'live_verified')
        self.assertTrue(out['liveValidated'])
        self.assertEqual(out['completedStages'], [stage for stage, _, _ in validation.STAGES])
        self.assertEqual(runner.call_count, 4)
        self.assertEqual(runner.call_args.args[0][-2:], ['scripts/daily_albums.py', '--check'])

    def test_started_failure_never_becomes_night_deferral_or_success(self):
        runner = Mock(side_effect=[None, None, RuntimeError('private diagnostic')])
        out = validation.validate_sources(lambda: True, runner)
        self.assertEqual(out['status'], 'failed')
        self.assertEqual(out['failedStage'], 'fresh_public_collection')
        self.assertFalse(out['liveValidated'])
        self.assertEqual(runner.call_count, 3)
        self.assertNotIn('private diagnostic', str(out))

    def test_workflow_uses_read_only_validation_and_keeps_pr_only_trigger(self):
        source = (ROOT/'.github/workflows/albums-validate.yml').read_text()
        self.assertIn('pull_request:', source)
        self.assertNotIn('schedule:', source)
        self.assertNotIn('workflow_dispatch:', source)
        self.assertNotIn('ISEGYE_SFTP_PASSWORD', source)
        self.assertIn('python scripts/album_source_validation.py', source)
        self.assertIn('albums-source-validation.json', source)


if __name__ == '__main__':
    unittest.main()
