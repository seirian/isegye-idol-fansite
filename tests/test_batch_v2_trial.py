"""V2 safety boundaries: real parser reuse, durable claims, exact output proof."""
import copy
from datetime import datetime, timedelta, timezone
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import batch_v2_core as core
import batch_v2_trial as trial
from batch_v2_store import Budget, StoreConflict, DeliveryUnknown
from album_capture_recovery import read_capture


class MemoryStore:
    def __init__(self, config):
        self.ledger = core.new_ledger(config)
        self.control = {'schemaVersion': 1, 'trialId': config['trialId'], 'paused': False, 'stopRequested': False}
        self.revision = 1
        self.events_at_read = []
        self.critical = False
        self.fail_write = False
        self.lost_ack = False
        self.writes = 0

    def load_json(self, path):
        if path.endswith('/control.json'):
            return copy.deepcopy(self.control), str(self.revision)
        self.events_at_read.append([x['event']['type'] for x in self.ledger['events']])
        return copy.deepcopy(self.ledger), str(self.revision)

    def compare_and_swap_json(self, path, doc, expected_revision):
        self.writes += 1
        if self.fail_write:
            raise DeliveryUnknown('write_not_acknowledged')
        if expected_revision != str(self.revision):
            raise StoreConflict('conflict')
        self.ledger = copy.deepcopy(doc)
        self.revision += 1
        if self.lost_ack:
            self.lost_ack = False
            raise DeliveryUnknown('ack_lost_after_commit')
        return str(self.revision)


class TrialTests(unittest.TestCase):
    def setUp(self):
        self.at = datetime(2026, 11, 30, 13, 12, tzinfo=timezone.utc)  # 22:12 KST
        self.due = self.at.replace(minute=0)
        self.config = core.normalize_config({'trialId': 'trial-test', 'repository': trial.REPOSITORY,
            'trialBranch': 'experiment/batch-v2-72h', 'ledgerBranch': 'batch-v2-trial-ledger',
            'createdAt': (self.at - timedelta(minutes=15)).isoformat(), 'codeRevision': 'a' * 64,
            'policyRevision': 'b' * 40})
        self.owner = {'worker': 'test-worker', 'runId': 70, 'runAttempt': 1,
                      'codeRevision': self.config['codeRevision'], 'checkoutRevision': 'c' * 40}
        self.request = core.make_request(self.config, 'inspection', self.due, self.at)
        self.child = core.make_request(self.config, 'capture', self.due, self.at,
                                      parent_request_id=self.request['requestId'])
        self.pauses = {'schemaVersion': 1, 'repository': trial.REPOSITORY, 'checkedAt': self.at.isoformat(),
            'pauses': {'trial': False, 'global': False, 'batches': {kind: False for kind in trial.BATCHES}},
            'provenance': {'source': 'github-actions-environment-variables', 'environment': 'production',
                          'deployment': False, 'runId': 70, 'runAttempt': 1, 'headSha': 'c' * 40,
                          'repositoryScopeChecked': True}}
        self.store = MemoryStore(self.config)

    def raw_capture(self, at=None, run_id=70, attempt=1):
        at = at or self.at
        from batch_publication_evidence import CAPTURE_SOURCES
        return {'schemaVersion': 1, 'repository': trial.REPOSITORY, 'workflow': 'melon-chart-capture.yml',
                'runId': run_id, 'runAttempt': attempt, 'checkedAt': at.isoformat(),
                'sourceType': 'melon_public_full_chart', 'status': 'complete', 'errors': {},
                'charts': {kind: {'source': CAPTURE_SOURCES[kind], 'sourceAt': self.due.isoformat(),
                                 'responseSha256': 'd' * 64,
                                 'rows': [[str(1000 + rank), rank] for rank in range(1, 101)]}
                           for kind in trial.CHARTS}}

    def v2_capture(self):
        return trial.v2_capture_document(self.raw_capture(), self.config, self.child, self.owner, self.at)

    @staticmethod
    def zip_bytes(members):
        output = io.BytesIO()
        with zipfile.ZipFile(output, 'w', zipfile.ZIP_DEFLATED) as z:
            for name, value in members.items():
                z.writestr(name, value if isinstance(value, bytes) else trial.encoded(value))
        return output.getvalue()

    def artifact_transport(self, members):
        raw = self.zip_bytes(members)
        run = {'id': 70, 'run_attempt': 1, 'head_branch': self.config['trialBranch'],
               'head_sha': 'c' * 40, 'repository': {'full_name': trial.REPOSITORY},
               'head_repository': {'full_name': trial.REPOSITORY}, 'event': 'push',
               'path': '.github/workflows/batch-v2-trial.yml'}
        artifact = {'id': 80, 'name': 'batch-v2-shadow-70-1', 'expired': False,
                    'digest': 'sha256:' + trial.digest(raw), 'size_in_bytes': len(raw),
                    'workflow_run': {'id': 70, 'head_branch': self.config['trialBranch'], 'head_sha': 'c' * 40}}
        def transport(path, **_):
            return {'actions/runs/70/attempts/1': run, 'actions/artifacts/80': artifact,
                    'actions/artifacts/80/zip': raw}[path]
        return transport, artifact, run

    def empty_v1(self, path, **_):
        if path == 'git/ref/heads/main':
            return {'object': {'sha': 'b' * 40}}
        if '/runs?' in path:
            return {'total_count': 0, 'workflow_runs': []}
        raise AssertionError(path)

    def test_read_transport_denies_every_write_before_transport(self):
        called = []
        client = trial.ReadOnlyClient(lambda *a, **kw: called.append(a))
        for method in ('POST', 'PATCH', 'DELETE', 'PUT'):
            with self.assertRaisesRegex(trial.TrialError, 'read_only_transport'):
                client('actions/workflows/albums-daily.yml/dispatches', method, {'ref': 'main'})
        self.assertEqual(called, [])
        self.assertEqual(client.calls, 0)
        self.assertEqual(client.summary()['deniedMutationAttempts'], 4)

    def test_read_allowlist_rejects_cross_repository_unbounded_and_issue_paths(self):
        client = trial.ReadOnlyClient(lambda *a, **k: self.fail('unexpected transport'))
        for path in ('https://api.github.com/repos/other/repo/actions/runs',
                     'git/ref/heads/other', 'issues', 'actions/secrets',
                     'actions/workflows/albums-daily.yml/runs?per_page=100&page=21'):
            with self.assertRaisesRegex(trial.TrialError, 'endpoint_not_allowed'):
                client(path)

    def test_budget_counts_failed_reads_and_rate_headers_not_external_usage(self):
        budget = Budget()
        client = trial.ReadOnlyClient(lambda *a, **k: ({'object': {'sha': 'b' * 40}},
            {'httpStatus': 200, 'rateLimitRemaining': 700, 'rateLimitReset': 1900000000}), max_calls=2, budget=budget)
        client('git/ref/heads/main'); client('git/ref/heads/main')
        with self.assertRaisesRegex(Exception, 'budget'):
            client('git/ref/heads/main')
        self.assertEqual(budget.calls, 2)
        self.assertEqual(client.summary()['minimumRateRemaining'], 700)
        self.assertFalse(client.summary()['artifactUploadIncluded'])

    def test_pause_scope_identity_freshness_and_unknown(self):
        pauses = trial.validate_pauses(self.pauses, self.config, self.at, self.owner)
        self.assertIs(pauses['global'], False)
        unknown = copy.deepcopy(self.pauses)
        del unknown['pauses']['batches']['capture']
        self.assertIsNone(trial.validate_pauses(unknown, self.config, self.at, self.owner)['batches']['capture'])
        with self.assertRaisesRegex(trial.TrialError, 'stale'):
            trial.validate_pauses(self.pauses, self.config, self.at + timedelta(minutes=11), self.owner)
        wrong = copy.deepcopy(self.pauses); wrong['provenance']['runAttempt'] = 2
        with self.assertRaisesRegex(trial.TrialError, 'identity'):
            trial.validate_pauses(wrong, self.config, self.at, self.owner)
        wrong = copy.deepcopy(self.pauses); wrong['pauses']['global'] = 'false'
        with self.assertRaisesRegex(trial.TrialError, 'invalid_pause'):
            trial.validate_pauses(wrong, self.config, self.at, self.owner)

    def test_production_pause_environment_cannot_override_global_true(self):
        with trial.baseline_pause_environment(True, False, 'production'):
            self.assertEqual(os.environ['PRODUCTION_PAUSED'], 'true')

    def test_v2_schema_is_never_importable_as_v1_capture(self):
        document = self.v2_capture()
        self.assertNotIn('sourceType', document)
        self.assertEqual(document['schemaVersion'], 2)
        for filename in (trial.CAPTURE_FILE, 'melon-chart-capture.json'):
            raw = self.zip_bytes({filename: document})
            with self.assertRaises(ValueError):
                read_capture(raw, 'sha256:' + trial.digest(raw), 70, 1, self.at)

    def test_original_source_clock_not_relabelled(self):
        raw = self.raw_capture()
        raw['charts']['melon_top100']['sourceAt'] = (self.due - timedelta(hours=1)).isoformat()
        with self.assertRaises(ValueError):
            trial.v2_capture_document(raw, self.config, self.child, self.owner, self.at)
        valid = self.v2_capture(); valid['charts']['melon_top100']['rows'][0][1] = 2
        with self.assertRaisesRegex(trial.TrialError, 'ranks'):
            trial.validate_v2_capture(valid, self.config, self.child, self.owner)

    def test_comparison_normalizes_order_and_never_compares_different_hours(self):
        current = self.v2_capture(); old = self.raw_capture()
        old['charts']['melon_top100']['rows'].reverse()
        matched = trial.compare_charts(current, old)
        self.assertEqual(matched['state'], 'match')
        self.assertEqual(matched['rowsCompared'], 200)
        old['charts']['melon_top100']['sourceAt'] = (self.due - timedelta(hours=1)).isoformat()
        different = trial.compare_charts(current, old)
        self.assertEqual(different['state'], 'incomplete')
        self.assertEqual(different['chartsCompared'], 1)
        self.assertEqual(different['charts']['melon_top100']['state'], 'different_source_hour')

    def test_rank_disagreement_stays_disagreement_and_raw_rows_not_in_summary(self):
        old = self.raw_capture()
        old['charts']['melon_top100']['rows'][0][1], old['charts']['melon_top100']['rows'][1][1] = 2, 1
        result = trial.compare_charts(self.v2_capture(), old)
        self.assertEqual(result['state'], 'mismatch')
        self.assertEqual(result['charts']['melon_top100']['differentSongRankPairs'], 2)
        self.assertNotIn('rows', result['charts']['melon_top100'])

    def test_artifact_exact_provenance_digest_and_members(self):
        members = {trial.REPORT_FILE: {}, trial.RECEIPT_FILE: {}}
        transport, artifact, run = self.artifact_transport(members)
        result, actual = trial.verified_artifact(trial.ReadOnlyClient(transport), self.config,
            self.owner, 80, artifact['name'], artifact['digest'])
        self.assertEqual(set(actual), set(members))
        run['head_branch'] = 'main'
        with self.assertRaisesRegex(trial.TrialError, 'untrusted_trial_run'):
            trial.verified_artifact(trial.ReadOnlyClient(transport), self.config,
                self.owner, 80, artifact['name'], artifact['digest'])
        transport, artifact, _ = self.artifact_transport({**members, '../private.json': {}})
        with self.assertRaisesRegex(trial.TrialError, 'members'):
            trial.verified_artifact(trial.ReadOnlyClient(transport), self.config,
                self.owner, 80, artifact['name'], artifact['digest'])

    def test_local_success_never_sets_t0_and_exact_artifact_readback_does(self):
        with tempfile.TemporaryDirectory() as path:
            called = []
            def capture(**kw):
                states = core.materialize(self.store.ledger)
                self.assertEqual(states[self.child['requestId']]['stage'], 'executing')
                self.assertTrue(any('executing' in rows for rows in self.store.events_at_read))
                called.append(kw)
                return self.raw_capture(**kw)
            result = trial.execute(self.config, self.request, self.pauses, self.store,
                self.owner, path, client=trial.ReadOnlyClient(self.empty_v1), capture_fn=capture, now=lambda: self.at)
            self.assertEqual(len(called), 1)
            self.assertIsNone(core.trial_status(self.store.ledger, self.at)['firstVerifiedCycleAt'])
            self.assertEqual(core.materialize(self.store.ledger)[self.child['requestId']]['stage'], 'collected')
            report = json.loads(Path(path, trial.REPORT_FILE).read_text())
            self.assertEqual(len(report['decisions']), 8)
            self.assertEqual(report['dataAgreement']['state'], 'unavailable')
            self.assertNotIn('"rows":', json.dumps(report))
            # Duplicate execute is a receipt lookup, not a second live collector.
            repeated = trial.execute(self.config, self.request, self.pauses, self.store,
                self.owner, path, client=trial.ReadOnlyClient(self.empty_v1), capture_fn=capture, now=lambda: self.at)
            self.assertEqual(repeated['status'], 'not_started')
            self.assertEqual(len(called), 1)
            members = {name: Path(path, name).read_bytes() for name in
                       (trial.REPORT_FILE, trial.RECEIPT_FILE, trial.CAPTURE_FILE)}
            transport, artifact, _ = self.artifact_transport(members)
            verified = trial.finalize(self.config, self.request, self.store, self.owner, 80,
                artifact['name'], artifact['digest'], client=trial.ReadOnlyClient(transport), now=lambda: self.at)
            self.assertTrue(verified['liveCaptureVerified'])
            self.assertEqual(core.materialize(self.store.ledger)[self.child['requestId']]['stage'], 'output_verified')
            self.assertIsNotNone(verified['trial']['firstVerifiedCycleAt'])
            self.assertEqual(verified['productionWriteCalls'], 0)

    def test_unknown_capture_pause_blocks_public_read_without_blocking_truthful_observer(self):
        self.pauses['pauses']['batches']['capture'] = None
        with tempfile.TemporaryDirectory() as path:
            result = trial.execute(self.config, self.request, self.pauses, self.store,
                self.owner, path, client=trial.ReadOnlyClient(self.empty_v1),
                capture_fn=lambda **_: self.fail('capture must not run'), now=lambda: self.at)
            states = core.materialize(self.store.ledger)
            self.assertEqual(states[self.child['requestId']]['stage'], 'rejected')
            self.assertEqual(states[self.child['requestId']]['firstFailure']['reason'], 'pause_state_unknown')
            self.assertIsNone(core.trial_status(self.store.ledger, self.at)['firstVerifiedCycleAt'])
            self.assertFalse(result['summary']['inspectionComplete'])

    def test_remote_trial_stop_is_checked_before_any_public_or_v1_reads(self):
        self.store.control['stopRequested'] = True
        with tempfile.TemporaryDirectory() as path:
            result = trial.execute(self.config, self.request, self.pauses, self.store, self.owner, path,
                client=trial.ReadOnlyClient(lambda *a, **k: self.fail('no API inspection')),
                capture_fn=lambda **_: self.fail('no public read'), now=lambda: self.at)
            self.assertEqual(result['stage'], 'rejected')

    def test_durable_write_unknown_prevents_any_public_work(self):
        self.store.fail_write = True
        with tempfile.TemporaryDirectory() as path:
            with self.assertRaises(DeliveryUnknown):
                trial.execute(self.config, self.request, self.pauses, self.store, self.owner, path,
                    client=trial.ReadOnlyClient(self.empty_v1),
                    capture_fn=lambda **_: self.fail('must not collect'), now=lambda: self.at)
        self.assertEqual(self.store.writes, 1)

    def test_exact_readback_reconciles_lost_ack_without_resubmitting(self):
        journal = trial.Journal(self.config, self.store)
        self.store.lost_ack = True
        journal.event(self.request, 'requested', self.at)
        self.assertEqual(self.store.writes, 1)
        self.assertEqual(len(self.store.ledger['events']), 1)

    def test_night_observer_does_not_fabricate_capture_child_or_t0(self):
        at = self.at + timedelta(hours=3)  # 01:12 KST
        request = core.make_request(self.config, 'inspection', at.replace(minute=0), at)
        self.pauses['checkedAt'] = at.isoformat()
        with tempfile.TemporaryDirectory() as path:
            trial.execute(self.config, request, self.pauses, self.store, self.owner, path,
                client=trial.ReadOnlyClient(self.empty_v1),
                capture_fn=lambda **_: self.fail('night pause'), now=lambda: at)
            states = core.materialize(self.store.ledger)
            self.assertEqual(len(states), 1)
            self.assertEqual(json.loads(Path(path, trial.REPORT_FILE).read_text())['liveCapture']['state'], 'not_due')

    def test_changed_uploaded_report_cannot_replace_collected_payload(self):
        with tempfile.TemporaryDirectory() as path:
            trial.execute(self.config, self.request, self.pauses, self.store, self.owner, path,
                client=trial.ReadOnlyClient(self.empty_v1), capture_fn=self.raw_capture, now=lambda: self.at)
            members = {name: Path(path, name).read_bytes() for name in
                       (trial.REPORT_FILE, trial.RECEIPT_FILE, trial.CAPTURE_FILE)}
            report = trial.strict_json(members[trial.REPORT_FILE]); report['summary']['inspectionErrors'] = 91
            members[trial.REPORT_FILE] = trial.encoded(report)
            receipt = trial.strict_json(members[trial.RECEIPT_FILE]); receipt['reportSha256'] = trial.digest(members[trial.REPORT_FILE])
            members[trial.RECEIPT_FILE] = trial.encoded(receipt)
            transport, artifact, _ = self.artifact_transport(members)
            with self.assertRaisesRegex(trial.TrialError, 'collected_payload_mismatch'):
                trial.finalize(self.config, self.request, self.store, self.owner, 80,
                    artifact['name'], artifact['digest'], client=trial.ReadOnlyClient(transport), now=lambda: self.at)
            self.assertIsNone(core.trial_status(self.store.ledger, self.at)['firstVerifiedCycleAt'])

    def test_duplicate_json_keys_rejected(self):
        with self.assertRaisesRegex(trial.TrialError, 'duplicate_json_key'):
            trial.strict_json(b'{"state":"failed","state":"success"}')

    def test_default_collector_reuses_actual_parser_but_only_writes_v2_document(self):
        import album_chart_capture as collector
        html = ('<div class="calendar_prid"><span class="year">2026.11.30</span>'
                '<span class="hour">22:00</span></div><table>' + ''.join(
                    f'<tr data-song-no="{1000 + rank}"><td><span class="rank">{rank}</span></td></tr>'
                    for rank in range(1, 101)) + '</table>').encode()
        with tempfile.TemporaryDirectory() as path, patch.object(collector, 'fetch', return_value=html) as fetch:
            trial.execute(self.config, self.request, self.pauses, self.store, self.owner, path,
                client=trial.ReadOnlyClient(self.empty_v1), now=lambda: self.at)
            document = trial.strict_json(Path(path, trial.CAPTURE_FILE).read_bytes())
            self.assertEqual(fetch.call_count, 2)
            self.assertEqual(document['status'], 'complete')
            self.assertEqual(document['charts']['melon_top100']['rows'][0], ['1001', 1])
            self.assertEqual(document['charts']['melon_hot100']['sourceAt'], self.due.isoformat())
            self.assertFalse(Path(path, 'melon-chart-capture.json').exists())

    def test_original_v1_zip_verified_before_same_hour_data_agreement(self):
        run = {'id': 150, 'run_attempt': 1, 'head_sha': 'b' * 40, 'head_branch': 'main',
               'path': '.github/workflows/melon-chart-capture.yml', 'event': 'schedule',
               'status': 'completed', 'conclusion': 'success',
               'created_at': (self.at - timedelta(minutes=6)).isoformat(),
               'run_started_at': (self.at - timedelta(minutes=6)).isoformat(),
               'repository': {'full_name': trial.REPOSITORY}, 'head_repository': {'full_name': trial.REPOSITORY}}
        raw = self.zip_bytes({'melon-chart-capture.json': self.raw_capture(run_id=150)})
        artifact = {'id': 160, 'name': 'melon-chart-capture-150-1', 'expired': False,
                    'digest': 'sha256:' + trial.digest(raw), 'size_in_bytes': len(raw),
                    'workflow_run': {'id': 150, 'head_sha': 'b' * 40, 'head_branch': 'main'}}
        def transport(path, **_):
            return {'actions/workflows/melon-chart-capture.yml/runs?per_page=100&page=1':
                        {'total_count': 1, 'workflow_runs': [run]},
                    'actions/runs/150/artifacts?per_page=100': {'total_count': 1, 'artifacts': [artifact]},
                    'actions/artifacts/160/zip': raw}[path]
        pauses = trial.validate_pauses(self.pauses, self.config, self.at, self.owner)
        facts, baseline, recorder, captured = trial.inspect_facts('capture', self.config, pauses, self.at,
            trial.ReadOnlyClient(transport))
        self.assertEqual(baseline['state'], 'healthy')
        self.assertTrue(facts['historyComplete'])
        self.assertEqual(facts['outcome']['scope'], 'v1_artifact')
        comparison = trial.compare_charts(self.v2_capture(), captured, run, trial._artifact_reference(recorder, run))
        self.assertEqual(comparison['state'], 'match')
        self.assertEqual(comparison['v1Artifact']['digest'], artifact['digest'])
        artifact['digest'] = 'sha256:' + '0' * 64
        _, failed, _, absent = trial.inspect_facts('capture', self.config, pauses, self.at,
            trial.ReadOnlyClient(transport))
        self.assertEqual(failed['state'], 'inspection_failed')
        self.assertIsNone(absent)

    def test_legacy_publication_time_is_not_fabricated_as_readback_time(self):
        row = {'batch': 'albums', 'state': 'healthy', 'dueAt': self.due.isoformat(),
               'inspection': {'complete': True}, 'publicationEvidence': {
                   'status': 'published', 'publishedAt': self.at.isoformat(), 'verifiedReadback': True}}
        pauses = trial.validate_pauses(self.pauses, self.config, self.at, self.owner)
        with patch.object(trial.baseline, 'inspect_batch', return_value=row), \
                patch.object(trial, 'validated_health', return_value=(True, None)):
            facts, _, _, _ = trial.inspect_facts('albums', self.config, pauses, self.at,
                trial.ReadOnlyClient(self.empty_v1))
        self.assertIsNone(facts['outcome'])
        self.assertEqual(facts['outcomeUncertainty'], 'readback_clock_not_reported')

    def test_real_store_budget_preserves_final_delivery_after_eighty_v1_reads(self):
        # Use the immutable Git-object transport fake, not a zero-cost memory
        # journal: every load/CAS/readback is charged by the real store adapter.
        from test_batch_v2_store import GitAPI
        from batch_v2_store import GitLedgerStore, canonical
        api = GitAPI()
        api.path = f"trials/{self.config['trialId']}/ledger.json"
        api.control_path = f"trials/{self.config['trialId']}/control.json"
        tree = api.tree({api.path: api.blob(canonical(core.new_ledger(self.config))),
                         api.control_path: api.blob(canonical(self.store.control))})
        api.head = api.commit(tree, [])
        store = GitLedgerStore(trial_id=self.config['trialId'], api=api)
        client = trial.ReadOnlyClient(self.empty_v1, budget=store.budget)
        inspect = trial.inspect_facts
        def longer_inspection(kind, config, pauses, at, getter):
            for _ in range(9):
                getter('git/ref/heads/main')
            return inspect(kind, config, pauses, at, getter)
        with tempfile.TemporaryDirectory() as path:
            with patch.object(trial, 'inspect_facts', side_effect=longer_inspection):
                trial.execute(self.config, self.request, self.pauses, store, self.owner, path,
                    client=client, capture_fn=self.raw_capture, now=lambda: self.at)
            self.assertGreaterEqual(client.calls, 80)
            members = {name: Path(path, name).read_bytes() for name in
                       (trial.REPORT_FILE, trial.RECEIPT_FILE, trial.CAPTURE_FILE)}
            transport, artifact, _ = self.artifact_transport(members)
            verified = trial.finalize(self.config, self.request, store, self.owner, 80,
                artifact['name'], artifact['digest'],
                client=trial.ReadOnlyClient(transport, budget=store.budget, critical=True), now=lambda: self.at)
            self.assertTrue(verified['liveCaptureVerified'])
            self.assertLessEqual(store.budget.calls, store.budget.max_calls)
            self.assertGreater(store.budget.calls, store.budget.max_calls - store.budget.reserve)
            self.assertFalse(store.critical)


if __name__ == '__main__':
    unittest.main()
