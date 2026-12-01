from copy import deepcopy
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import batch_v2_core as core
import batch_v2_request as request


class RequestTests(unittest.TestCase):
    def setUp(self):
        self.config = {'trialId': 'test', 'repository': core.REPOSITORY,
            'trialBranch': 'experiment/batch-v2-72h', 'ledgerBranch': 'batch-v2-trial-ledger',
            'createdAt': '2026-11-30T15:00:00+00:00', 'codeRevision': 'a'*64, 'policyRevision': 'b'*40}
        self.document = core.make_request(self.config, 'inspection', '2026-11-30T15:00:00Z',
                                          '2026-11-30T15:10:00Z')
        self.env = {'GITHUB_REPOSITORY': core.REPOSITORY, 'GITHUB_REF': 'refs/heads/experiment/batch-v2-72h',
                    'GITHUB_EVENT_NAME': 'push', 'GITHUB_SHA': 'c'*40}
        self.path = 'trial/requests/test/2026-11-30T15.json'

    def _select(self, changed, revision=None, document=None):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / self.path
            path.parent.mkdir(parents=True)
            path.write_bytes(core.canonical(document or self.document))
            def git(args):
                return (revision or self.env['GITHUB_SHA']) if args[0] == 'rev-parse' else changed
            with patch.object(request, 'ROOT', Path(root)), patch.object(request, 'validate_manifest'):
                return request.select(self.config, self.env, git)

    def test_exact_added_request_is_bound_to_commit_and_due_hour(self):
        self.assertEqual(self.path, self._select('A\t' + self.path))

    def test_replacement_extra_file_and_wrong_checkout_rejected(self):
        for diff in ('M\t' + self.path, 'A\t' + self.path + '\nM\tscripts/batch_v2_core.py',
                     'A\ttrial/requests/other/2026-11-30T15.json'):
            with self.assertRaises(core.InvalidEvidence):
                self._select(diff)
        with self.assertRaisesRegex(core.InvalidEvidence, 'checkout_mismatch'):
            self._select('A\t' + self.path, revision='d'*40)

    def test_different_hour_payload_cannot_hide_under_current_request_path(self):
        doc = core.make_request(self.config, 'inspection', '2026-11-30T14:00:00Z',
                                '2026-11-30T15:10:00Z')
        with self.assertRaisesRegex(core.InvalidEvidence, 'request_slot_mismatch'):
            self._select('A\t' + self.path, document=doc)

    def test_repository_stop_survives_environment_false_and_malformed_is_unknown(self):
        original = {'schemaVersion': 1, 'pauses': {'trial': False, 'global': False,
            'batches': {batch: False for batch in request.VARIABLES}}, 'provenance': {}}
        env = {value: '' for value in request.VARIABLES.values()}
        env['PRODUCTION_PAUSED'] = 'true'
        env['ISEGYE_ALBUMS_PAUSED'] = 'TRUE'
        merged = request.combine_pauses(original, env)
        self.assertTrue(merged['pauses']['global'])
        self.assertIsNone(merged['pauses']['batches']['capture'])
        self.assertFalse(original['pauses']['global'])

    def test_environment_stop_survives_repository_false(self):
        document = {'schemaVersion': 1, 'pauses': {'trial': False, 'global': False,
            'batches': {batch: False for batch in request.VARIABLES}}, 'provenance': {}}
        document['pauses']['batches']['albums'] = True
        result = request.combine_pauses(document, {name: '' for name in request.VARIABLES.values()})
        self.assertTrue(result['pauses']['batches']['albums'])


if __name__ == '__main__':
    unittest.main()
