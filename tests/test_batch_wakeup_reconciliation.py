"""Supersession preserves ambiguity and cannot authorize a new dispatch."""
from contextlib import redirect_stdout
import copy
from datetime import datetime, timedelta
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import batch_watchdog as policy
import batch_wakeup_reconciliation as reconciliation

REQUEST = datetime(2026, 11, 30, 3, 16, 20, tzinfo=policy.UTC)
CHECKED = datetime(2026, 11, 30, 3, 45, 20, tzinfo=policy.UTC)


def run(ident, workflow, start, conclusion, attempt=1, event='schedule', head='c' * 40):
    return {'id': ident, 'run_attempt': attempt, 'head_sha': head, 'head_branch': 'main',
            'repository': {'full_name': policy.REPO}, 'head_repository': {'full_name': policy.REPO},
            'path': '.github/workflows/' + workflow, 'event': event, 'status': 'completed',
            'conclusion': conclusion, 'run_started_at': start.isoformat(),
            'updated_at': (start + timedelta(minutes=1)).isoformat()}


def inspection(workflow):
    return {'scope': 'workflow', 'workflow': workflow, 'pageSize': 100, 'pageBudget': 20,
            'pagesRead': 4, 'expectedRuns': 317, 'observedRuns': 317, 'mainRuns': 315,
            'complete': True}


def local_artifact(source, report, prefix, ident):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(prefix + '.json', json.dumps(report))
    raw = buffer.getvalue()
    artifact = {'id': ident, 'name': f"{prefix}-{source['id']}-{source['run_attempt']}",
                'expired': False, 'size_in_bytes': len(raw),
                'digest': 'sha256:' + hashlib.sha256(raw).hexdigest(),
                'workflow_run': {'id': source['id'], 'head_branch': 'main', 'head_sha': source['head_sha']}}
    _, verified = reconciliation.verify_local_archive(source, artifact, raw, prefix)
    return artifact, raw, verified


class Reconciliation(unittest.TestCase):
    def setUp(self):
        self.gate_run = run(100, reconciliation.GATE, REQUEST - timedelta(seconds=30), 'failure',
                            attempt=15, event='workflow_run', head='a' * 40)
        self.gate = {'schemaVersion': 1, 'kind': 'guarded_watchdog_wakeup', 'target': reconciliation.CONTROLLER,
                     'mode': 'apply', 'state': 'request_unknown', 'requestOutcome': 'unconfirmed',
                     'runId': 100, 'runAttempt': 15, 'runHeadSha': 'a' * 40, 'policyRevision': 'b' * 40,
                     'expectedHead': 'b' * 40, 'requestAttempted': True, 'recoveryRequestSent': False,
                     'recheckedBeforeDispatch': True, 'requestAttemptedAt': REQUEST.isoformat(),
                     'checkedAt': (REQUEST - timedelta(seconds=5)).isoformat(),
                     'dueSlots': {kind: policy.due_slot(kind, REQUEST).isoformat()
                                  for kind in policy.SPECS if kind != 'production'},
                     'inspection': inspection(reconciliation.CONTROLLER)}
        self.controller_run = run(200, reconciliation.CONTROLLER, CHECKED - timedelta(seconds=10), 'success')
        self.report = {'schemaVersion': 2, 'mode': 'apply', 'state': 'pending',
                       'checkedAt': CHECKED.isoformat(), 'batches': []}
        for kind, (workflow, _, _) in policy.SPECS.items():
            self.report['batches'].append({'batch': kind, 'workflow': workflow, 'checkedAt': CHECKED.isoformat(),
                                          'dueAt': policy.due_slot(kind, CHECKED).isoformat() if kind != 'production' else None,
                                          'state': 'active' if kind == 'production' else 'healthy',
                                          'inspection': inspection(workflow), 'inspectedRuns': 315})
        self.report['batches'][-1].update(activeRuns=[300], latestAttempt={
            'runId': 300, 'attempt': 1, 'status': 'in_progress', 'event': 'workflow_dispatch',
            'startedAt': (CHECKED - timedelta(minutes=20)).isoformat()})
        self.verification = {}
        self.archives = {}
        self.refresh()

    def refresh(self):
        for kind, source, report, prefix, ident in (
                ('gate', self.gate_run, self.gate, 'batch-watchdog-wakeup', 10),
                ('controller', self.controller_run, self.report, 'batch-watchdog', 20)):
            artifact, raw, proof = local_artifact(source, report, prefix, ident)
            self.verification[kind] = proof
            self.archives[kind] = (artifact, raw)

    def check(self):
        return reconciliation.reconcile({'run': self.gate_run, 'report': self.gate},
                                        self.controller_run, self.report, self.verification)

    def assertBlocked(self):
        result = self.check()
        self.assertEqual(result['state'], 'unreconciled')
        self.assertIs(result['intentSatisfied'], False)
        self.assertIs(result['authorizesDispatch'], False)
        self.assertEqual(result['originalRequestOutcome'], 'unconfirmed')
        return result

    def test_later_schedule_inspection_supersedes_intent_not_original_delivery(self):
        self.verification['controller']['auditedPolicyRevision'] = 'd' * 40
        result = self.check()
        self.assertEqual(result['state'], 'superseded_by_verified_controller')
        self.assertIs(result['intentSatisfied'], True)
        self.assertEqual(result['originalRequestOutcome'], 'unconfirmed')
        self.assertEqual(result['successor']['event'], 'schedule')
        self.assertEqual(result['originalGate']['runHeadSha'], 'a' * 40)
        self.assertEqual(result['originalGate']['policyRevision'], 'b' * 40)
        self.assertEqual(result['successor']['runHeadSha'], 'c' * 40)
        self.assertEqual(result['successor']['auditedPolicyRevision'], 'd' * 40)
        self.assertIs(result['authorizesDispatch'], False)
        self.assertIs(result['currentHealthVerified'], False)
        self.assertIs(result['publicationVerified'], False)
        self.assertIs(result['requiresFreshGuardedInspection'], True)

    def test_completion_event_is_also_valid_without_claiming_dispatch_match(self):
        self.controller_run['event'] = 'workflow_run'
        self.assertEqual(self.check()['state'], 'superseded_by_verified_controller')

    def test_unknown_delivery_cannot_be_relabelled_accepted(self):
        for key, value in (('requestOutcome', 'accepted'), ('requestAttempted', False),
                           ('recoveryRequestSent', True), ('recheckedBeforeDispatch', False)):
            with self.subTest(key=key):
                original = self.gate[key]
                self.gate[key] = value
                self.refresh()
                self.assertBlocked()
                self.gate[key] = original

    def test_identity_and_terminal_status_are_required(self):
        original = copy.deepcopy(self.controller_run)
        for field, value in (('head_branch', 'feature'), ('path', '.github/workflows/production.yml'),
                             ('status', 'in_progress'), ('conclusion', 'failure'), ('run_attempt', True),
                             ('event', 'pull_request'), ('repository', {'full_name': 'elsewhere/repo'}),
                             ('head_repository', {'full_name': 'elsewhere/repo'})):
            with self.subTest(field=field):
                self.controller_run = dict(original, **{field: value})
                self.assertBlocked()
        self.controller_run = original

    def test_older_controller_or_row_cannot_satisfy_pending_request(self):
        self.controller_run['run_started_at'] = (REQUEST - timedelta(seconds=1)).isoformat()
        self.assertBlocked()
        self.controller_run['run_started_at'] = (CHECKED - timedelta(seconds=10)).isoformat()
        self.report['batches'][0]['checkedAt'] = REQUEST.isoformat()
        self.refresh()
        self.assertBlocked()

    def test_explicit_completion_clock_must_match_terminal_metadata(self):
        self.controller_run['completed_at'] = (CHECKED - timedelta(minutes=10)).isoformat()
        self.assertBlocked()

    def test_report_after_explicit_completion_is_rejected_before_updated_at(self):
        start = policy.clock(self.controller_run['run_started_at'])
        self.controller_run['completed_at'] = (start + timedelta(seconds=5)).isoformat()
        self.assertGreater(policy.clock(self.report['checkedAt']), policy.clock(self.controller_run['completed_at']))
        self.assertLess(policy.clock(self.report['checkedAt']), policy.clock(self.controller_run['updated_at']))
        self.assertBlocked()

    def test_row_after_explicit_completion_is_rejected(self):
        self.controller_run['completed_at'] = (CHECKED + timedelta(seconds=5)).isoformat()
        self.report['batches'][0]['checkedAt'] = (CHECKED + timedelta(seconds=10)).isoformat()
        self.refresh()
        self.assertBlocked()

    def test_scheduled_gate_is_not_a_valid_wakeup_origin(self):
        self.gate_run['event'] = 'schedule'
        self.assertBlocked()

    def test_all_targets_and_complete_histories_are_required(self):
        original = copy.deepcopy(self.report)
        changes = [lambda rows: rows.pop(), lambda rows: rows.__setitem__(-1, rows[0]),
                   lambda rows: rows[0].pop('inspection'),
                   lambda rows: rows[0]['inspection'].__setitem__('complete', False),
                   lambda rows: rows[0]['inspection'].__setitem__('observedRuns', 316),
                   lambda rows: rows[0]['inspection'].__setitem__('pagesRead', 1),
                   lambda rows: rows[0].__setitem__('inspectedRuns', 314)]
        for change in changes:
            with self.subTest(change=change):
                self.report = copy.deepcopy(original)
                change(self.report['batches'])
                self.refresh()
                self.assertBlocked()
        self.report = original

    def test_errors_and_unknown_row_states_do_not_unblock(self):
        row = self.report['batches'][0]
        for state in ('inspection_failed', 'request_unknown', 'dispatch', 'slot_changed', 'new_state'):
            with self.subTest(state=state):
                row['state'] = state
                self.refresh()
                self.assertBlocked()
        row['state'] = 'healthy'
        row['requestOutcome'] = 'unconfirmed'
        self.refresh()
        self.assertBlocked()

    def test_audit_or_incident_failure_is_not_apply_completion(self):
        self.report['mode'] = 'audit'
        self.refresh()
        self.assertBlocked()
        self.report['mode'] = 'apply'
        self.report['incidentError'] = 'GitHubAPIError'
        self.refresh()
        self.assertBlocked()

    def test_active_state_requires_explicit_consistent_run_provenance(self):
        original = copy.deepcopy(self.report['batches'][-1])
        for value in ([], [True], [300, 300], [301]):
            with self.subTest(activeRuns=value):
                self.report['batches'][-1] = dict(original, activeRuns=value)
                self.refresh()
                self.assertBlocked()
        self.report['batches'][-1] = copy.deepcopy(original)
        self.report['batches'][-1]['latestAttempt']['status'] = 'completed'
        self.refresh()
        self.assertBlocked()

    def test_older_active_run_may_coexist_with_newer_completed_attempt(self):
        latest = self.report['batches'][-1]['latestAttempt']
        latest.update(runId=301, status='completed')
        self.refresh()
        self.assertEqual(self.check()['state'], 'superseded_by_verified_controller')

    def test_active_runs_cannot_exceed_verified_history_count(self):
        row = self.report['batches'][-1]
        row['inspection'].update(pagesRead=1, expectedRuns=0, observedRuns=0, mainRuns=0)
        row['inspectedRuns'] = 0
        self.refresh()
        self.assertBlocked()
        row['inspection'].update(expectedRuns=1, observedRuns=1, mainRuns=1)
        row['inspectedRuns'] = 1
        row['latestAttempt'].update(runId=301, status='completed')
        self.refresh()
        self.assertBlocked()  # known older active + newer completed need at least two runs
        row['inspection'].update(expectedRuns=2, observedRuns=2, mainRuns=2)
        row['inspectedRuns'] = 2
        self.refresh()
        self.assertEqual(self.check()['state'], 'superseded_by_verified_controller')

    def test_slots_must_be_valid_at_both_inspections(self):
        original = self.gate['dueSlots']['albums']
        self.gate['dueSlots']['albums'] = (REQUEST - timedelta(hours=1)).isoformat()
        self.refresh()
        self.assertBlocked()
        self.gate['dueSlots']['albums'] = original
        self.report['batches'][0]['dueAt'] = (CHECKED - timedelta(hours=1)).isoformat()
        self.refresh()
        self.assertBlocked()

    def test_later_slot_can_supersede_without_time_based_expiry(self):
        later = CHECKED + timedelta(hours=1)
        self.controller_run['run_started_at'] = (later - timedelta(seconds=10)).isoformat()
        self.controller_run['updated_at'] = (later + timedelta(seconds=30)).isoformat()
        self.report['checkedAt'] = later.isoformat()
        for row in self.report['batches']:
            row['checkedAt'] = later.isoformat()
            if row['batch'] != 'production':
                row['dueAt'] = policy.due_slot(row['batch'], later).isoformat()
        self.refresh()
        self.assertEqual(self.check()['state'], 'superseded_by_verified_controller')
        self.report['batches'] = []
        self.refresh()
        self.assertBlocked()  # elapsed time alone is never a proof

    def test_consistent_report_state_is_required(self):
        self.report['state'] = 'checked'  # production is explicitly still active
        self.refresh()
        self.assertBlocked()

    def test_verified_archive_and_report_binding_are_required(self):
        self.verification['controller']['archiveVerified'] = False
        self.assertBlocked()
        self.refresh()
        self.verification['controller']['runAttempt'] = 2
        self.assertBlocked()
        self.refresh()
        self.report['batches'][0]['state'] = 'cooldown'  # altered outside the verified ZIP
        self.assertBlocked()

    def test_corrupt_or_wrong_attempt_zip_is_rejected(self):
        artifact, raw = self.archives['controller']
        with self.assertRaises(ValueError):
            reconciliation.verify_local_archive(self.controller_run, artifact, raw + b'x', 'batch-watchdog')
        artifact = dict(artifact, name='batch-watchdog-200-2')
        with self.assertRaises(ValueError):
            reconciliation.verify_local_archive(self.controller_run, artifact, raw, 'batch-watchdog')

    def test_cli_verifies_local_original_zip_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            args = []
            for kind, source in (('gate', self.gate_run), ('controller', self.controller_run)):
                artifact, raw = self.archives[kind]
                for name, value in (('run', source), ('artifact', artifact)):
                    path = root / (kind + '-' + name + '.json')
                    path.write_text(json.dumps(value))
                    args.extend(['--' + kind + '-' + name, str(path)])
                path = root / (kind + '.zip')
                path.write_bytes(raw)
                args.extend(['--' + kind + '-archive', str(path)])
            output = io.StringIO()
            with redirect_stdout(output):
                self.assertEqual(reconciliation.main(args), 0)
            result = json.loads(output.getvalue())
            self.assertEqual(result['state'], 'superseded_by_verified_controller')
            self.assertIs(result['authorizesDispatch'], False)


if __name__ == '__main__':
    unittest.main()
