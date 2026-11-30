import contextlib
from datetime import datetime, timedelta, timezone
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import batch_v2_core as core
import batch_v2_report as report


class Reports(unittest.TestCase):
    def setUp(self):
        self.due = datetime(2026, 11, 30, 13, tzinfo=timezone.utc)
        self.config = core.normalize_config({'trialId': 'report-test',
            'trialBranch': 'experiment/batch-v2-72h', 'ledgerBranch': 'batch-v2-trial-ledger',
            'createdAt': core.stamp(self.due - timedelta(hours=1)),
            'codeRevision': 'a' * 64, 'policyRevision': 'b' * 40})
        self.owner = {'worker': 'report-test', 'runId': 70, 'runAttempt': 1,
                      'codeRevision': 'a' * 64, 'checkoutRevision': 'c' * 40}
        self.ledger = core.new_ledger(self.config)
        self.summary = {'inspectionComplete': True, 'inspectedBatches': 8, 'inspectionErrors': 0,
            'decisionMatches': 8, 'decisionMismatches': 0, 'productionWriteCalls': 0, 'apiCalls': 10,
            'dataAgreement': {'state': 'match', 'chartsCompared': 2, 'rowsCompared': 200}}

    def emit(self, request, stage, at, evidence=None, reason=None):
        owner = None if stage == 'requested' else self.owner
        if stage == 'rejected' and core.materialize(self.ledger)[request['requestId']]['stage'] == 'requested':
            owner = None
        event = core.make_event(request, stage, at, owner=owner, evidence=evidence, reason=reason)
        self.ledger = core.append_event(self.ledger, event, self.ledger['head'])

    def executing(self, request, at):
        state = core.materialize(self.ledger)[request['requestId']]
        guard = core.execution_guard(request, {'guardScope': 'trial_ledger', 'ledgerHead': self.ledger['head'],
            'historyComplete': True, 'provenanceVerified': True, 'checkedAt': core.stamp(at),
            'globalPaused': False, 'batchPaused': False,
            'policyRevision': request['policyRevision'], 'codeRevision': request['codeRevision']}, at)
        self.emit(request, 'executing', at, {'claimHead': state['claimHead'], 'guard': guard})

    def collected(self, request, at):
        proof = core.evidence_identity(request, self.owner)
        proof.update(payloadSha256='d' * 64, observedAt=core.stamp(at),
            requiredSources=request['requiredSources'], sources={key: {'state': 'complete',
                'sourceAt': request['dueAt'], 'sha256': 'e' * 64, 'count': 100 if request['batch'] == 'capture' else 8}
                for key in request['requiredSources']})
        if request['batch'] == 'inspection':
            proof['summary'] = self.summary
        self.emit(request, 'collected', at, proof)

    def verified(self, request, at, summary=True, artifact=True):
        proof = core.evidence_identity(request, self.owner)
        proof.update(payloadSha256='d' * 64, readbackSha256='d' * 64,
                     readbackAt=core.stamp(at), allSourcesComplete=True)
        if request['batch'] == 'inspection' and summary:
            proof['summary'] = self.summary
        if artifact:
            proof['artifact'] = {'id': 80, 'runId': 70, 'runAttempt': 1, 'digest': 'sha256:' + 'f' * 64,
                                  'headSha': 'c' * 40, 'size': 1000}
        self.emit(request, 'output_verified', at, proof)

    def cycle(self, parent_summary=True, parent_artifact=True):
        parent = core.make_request(self.config, 'inspection', self.due, self.due + timedelta(minutes=6))
        self.emit(parent, 'requested', self.due + timedelta(minutes=6))
        self.emit(parent, 'received', self.due + timedelta(minutes=7))
        self.executing(parent, self.due + timedelta(minutes=8))
        child = core.make_request(self.config, 'capture', self.due, self.due + timedelta(minutes=8),
                                  parent_request_id=parent['requestId'])
        self.emit(child, 'requested', self.due + timedelta(minutes=8))
        self.emit(child, 'received', self.due + timedelta(minutes=8, seconds=1))
        self.executing(child, self.due + timedelta(minutes=8, seconds=2))
        self.collected(child, self.due + timedelta(minutes=9))
        self.collected(parent, self.due + timedelta(minutes=9, seconds=1))
        self.verified(child, self.due + timedelta(minutes=12))
        self.verified(parent, self.due + timedelta(minutes=12, seconds=1), parent_summary, parent_artifact)
        self.t0 = self.due + timedelta(minutes=12, seconds=2)
        self.emit(parent, 'cycle_verified', self.t0, {'liveCaptureRequestId': child['requestId'],
                  'ledgerReadbackHead': self.ledger['head'], 'plannedBatches': list(core.BATCHES)})
        return parent, child

    def test_no_t0_has_no_invented_expected_window_or_success(self):
        result = report.build_report(self.ledger, self.due)
        self.assertFalse(result['window']['started'])
        self.assertEqual(result['slots'], [])
        self.assertIsNone(result['window']['t0'])
        self.assertFalse(result['observationWindowComplete'])
        self.assertFalse(result['readyForCutover'])

    def test_verified_summary_urls_and_latencies(self):
        self.cycle()
        result = report.build_report(self.ledger, self.t0)
        self.assertEqual(result['counts']['dataAgreement']['match'], 1)
        self.assertEqual(result['counts']['decisions']['matches'], 8)
        self.assertEqual(result['latencySeconds']['inspection']['received']['p50'], 60)
        self.assertEqual(result['latencySeconds']['inspection']['executing']['p95'], 120)
        self.assertEqual(result['latencySeconds']['inspection']['output_verified']['max'], 361)
        self.assertTrue(result['slots'][0]['cycleVerified'])
        self.assertTrue(result['slots'][0]['inspection']['artifactUrl'].endswith('/runs/70/artifacts/80'))
        self.assertTrue(result['slots'][0]['capture']['runUrl'].endswith('/runs/70/attempts/1'))
        self.assertFalse(result['writeIsolation']['productionWritesExternallyVerified'])

    def test_72h_intersection_has_73_partial_hour_buckets_and_no_postwindow_growth(self):
        self.cycle()
        end = self.t0 + timedelta(hours=72)
        result = report.build_report(self.ledger, end + timedelta(hours=8))
        self.assertEqual(len(result['slots']), 73)
        self.assertEqual(result['slots'][0]['intersectionStartAt'], core.stamp(self.t0))
        self.assertEqual(result['slots'][-1]['intersectionEndAt'], core.stamp(end))
        self.assertEqual(result['counts']['stages']['inspection']['missing'], 72)
        self.assertGreater(result['counts']['dataAgreement']['unavailable'], 0)
        self.assertEqual(result['counts']['dataAgreement']['match'], 1)
        self.assertFalse(result['observationCoverageComplete'])
        self.assertFalse(result['readyForCutover'])

    def test_five_minute_grace_does_not_create_premature_missing_observer(self):
        self.cycle()
        before = report.build_report(self.ledger, self.due + timedelta(hours=1, minutes=4))
        after = report.build_report(self.ledger, self.due + timedelta(hours=1, minutes=5))
        self.assertEqual(len(before['slots']), 1)
        self.assertEqual(len(after['slots']), 2)
        self.assertEqual(after['slots'][1]['inspection']['stage'], 'missing')

    def test_collected_summary_cannot_be_counted_as_verified_agreement(self):
        self.cycle()
        due = self.due + timedelta(hours=1)
        parent = core.make_request(self.config, 'inspection', due, due + timedelta(minutes=6))
        self.emit(parent, 'requested', due + timedelta(minutes=6))
        self.emit(parent, 'received', due + timedelta(minutes=7))
        self.executing(parent, due + timedelta(minutes=8))
        self.collected(parent, due + timedelta(minutes=9))
        result = report.build_report(self.ledger, due + timedelta(minutes=12))
        self.assertEqual(result['counts']['dataAgreement']['match'], 1)
        self.assertEqual(result['counts']['dataAgreement']['unavailable'], 1)
        self.assertEqual(result['counts']['unresolvedRequests'], 1)
        self.assertEqual(result['slots'][1]['comparisonEvidence'], 'missing_verified_output_summary')

    def test_missing_verified_proof_summary_and_artifact_stay_incomplete(self):
        self.cycle(parent_summary=False, parent_artifact=False)
        result = report.build_report(self.ledger, self.t0)
        self.assertEqual(result['counts']['dataAgreement']['match'], 0)
        self.assertEqual(result['counts']['decisions']['missingVerifiedSummaries'], 1)
        self.assertEqual(result['counts']['incompleteArtifactReferences'], 1)
        self.assertIsNone(result['slots'][0]['inspection']['artifactUrl'])

    def test_epoch_change_never_resets_t0_or_erases_old_failure(self):
        before = self.due - timedelta(hours=1)
        failed = core.make_request(self.config, 'inspection', before, before + timedelta(minutes=6))
        self.emit(failed, 'requested', before + timedelta(minutes=6))
        self.emit(failed, 'rejected', before + timedelta(minutes=7), {'definitive': True}, 'paused')
        self.cycle()
        changed_at = self.t0 + timedelta(minutes=2)
        event = core.make_epoch_event(self.config, 'revision-2', '9' * 64, 'b' * 40, changed_at)
        self.ledger = core.append_event(self.ledger, event, self.ledger['head'])
        result = report.build_report(self.ledger, changed_at)
        self.assertEqual(result['window']['t0'], core.stamp(self.t0))
        self.assertTrue(result['code']['materialChangeAfterStart'])
        self.assertFalse(result['code']['t0Reset'])
        self.assertEqual(result['counts']['retainedFailureEvents'], 1)

    def test_cli_outputs_full_json_file_and_compact_stdout(self):
        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(directory, 'ledger.json'); output = Path(directory, 'report.json')
            ledger.write_bytes(core.canonical(self.ledger))
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                report.main(['--ledger', str(ledger), '--at', core.stamp(self.due), '--output', str(output)])
            self.assertIn('slots', json.loads(output.read_text()))
            self.assertNotIn('slots', json.loads(stdout.getvalue()))

    def test_percentiles_are_nearest_rank_and_empty_is_not_zero_latency(self):
        self.assertEqual(report.distribution(list(range(20))), {'count': 20, 'p50': 9, 'p95': 18, 'max': 19})
        self.assertIsNone(report.distribution([])['p50'])


if __name__ == '__main__':
    unittest.main()
