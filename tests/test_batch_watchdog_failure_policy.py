"""Bounded deterministic-failure circuit and idempotent incident reconciliation."""
from datetime import timedelta
from pathlib import Path
import copy
import json
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts'))
import batch_failure_evidence as failure
import batch_watchdog as policy
from test_batch_watchdog_reliability import AT, run

IDENTITIES = {'codeIdentity': 'b'*64, 'inputIdentity': 'c'*64}


def proof(candidate, reason='production_directory_conflict'):
    retry, stage = failure.REASONS[reason]
    result = {'schemaVersion': 1, 'kind': 'batch_failure', 'repository': policy.REPO,
        'workflow': 'production.yml', 'stage': stage, 'commit': candidate['head_sha'],
        'runId': candidate['id'], 'runAttempt': candidate['run_attempt'],
        'checkedAt': (policy.started(candidate)+timedelta(minutes=1)).isoformat(),
        'reasonCode': reason, 'retryClass': retry, **IDENTITIES}
    if reason in failure.GENERIC_REASONS.values() or reason == 'production_validation_failed':
        result['stageOutcome'] = 'failure'
    if reason == 'production_validation_failed':
        result['validationOutcome'] = 'failure'
    return result


class FailureCircuit(unittest.TestCase):
    def candidates(self):
        return [run(2, kind='production', minutes=30), run(1, kind='production', minutes=90, head_sha='d'*40)]

    def evaluate(self, candidates=None, reason='production_directory_conflict', mutate=None):
        candidates = candidates or self.candidates()
        def read(getter, candidate, prefix, name):
            result = proof(candidate, reason)
            if mutate: mutate(result)
            return result
        with patch.object(policy, 'read_json_artifact', side_effect=read), patch.object(failure, 'identities', return_value=IDENTITIES):
            return policy.production_failure_block(candidates, AT, Mock())

    def test_two_exact_failures_block_even_after_unrelated_commit(self):
        result = self.evaluate()
        self.assertEqual(result['state'], 'blocked_permanent')
        self.assertEqual([item['runId'] for item in result['failureEvidence']], [2, 1])
        self.assertTrue(result['requiresResolutionEvidence'])

    def test_single_failure_or_recent_success_does_not_claim_repetition(self):
        self.assertIsNone(self.evaluate(self.candidates()[:1]))
        values = self.candidates(); values[1]['conclusion'] = 'success'
        self.assertIsNone(self.evaluate(values))

    def test_related_code_or_input_change_invalidates_previous_block(self):
        for key in IDENTITIES:
            self.assertIsNone(self.evaluate(mutate=lambda value: value.update({key: '0'*64})))

    def test_unverified_provenance_never_authorizes_a_block(self):
        for field, value in [('runAttempt', 99), ('commit', 'f'*40), ('repository', 'other/repo'),
                             ('reasonCode', 'UNREVIEWED_RAW_ERROR'), ('retryClass', 'ignore')]:
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.evaluate(mutate=lambda doc: doc.update({field: value}))

    def test_missing_failure_report_holds_only_for_diagnostic_reconciliation(self):
        with patch.object(policy, 'read_json_artifact', side_effect=policy.EvidenceUnavailable('missing')):
            result = policy.production_failure_block(self.candidates(), AT, Mock())
        self.assertEqual(result['state'], 'inspection_failed')
        self.assertEqual(result['reasonCode'], 'production_failure_evidence_missing')
        self.assertEqual(result['failureEvidence'], [])
        self.assertEqual(result['failedAttempt']['id'], 2)
        self.assertTrue(result['requiresResolutionEvidence'])

    def test_hard_timeout_without_finalizer_is_held(self):
        candidates = self.candidates()[:1]; candidates[0]['conclusion'] = 'timed_out'
        with patch.object(policy, 'read_json_artifact', side_effect=policy.EvidenceUnavailable('missing')):
            self.assertEqual(policy.production_failure_block(candidates, AT, Mock())['state'], 'inspection_failed')

    def test_validation_failure_holds_first_attempt(self):
        result = self.evaluate(self.candidates()[:1], reason='production_validation_failed')
        self.assertEqual(result['state'], 'blocked_permanent')
        self.assertEqual(len(result['failureEvidence']), 1)
        self.assertTrue(result['requiresResolutionEvidence'])

    def test_generic_envelope_requires_actual_failed_stage(self):
        for reason in ('production_validation_failed', 'production_prepare_unclassified', 'production_deploy_unclassified'):
            with self.subTest(reason=reason), self.assertRaises(ValueError):
                self.evaluate(reason=reason, mutate=lambda value: value.update(stageOutcome='success'))

    def test_unknown_remote_write_is_not_resolved_by_changed_code(self):
        for reason in failure.MUTATION_UNKNOWN_REASONS:
            result = self.evaluate(reason=reason, mutate=lambda value: value.update(codeIdentity='0'*64))
            self.assertEqual(result['state'], 'request_unknown')
            self.assertFalse(result['failureEvidence'][0]['currentMaterialMatches'])

    def test_missing_production_evidence_does_not_stop_schedule_recovery(self):
        get = Mock(return_value={'object': {'sha': 'a'*40}})
        def runs(filename, *args, **kwargs):
            return [run(kind='production', minutes=30)] if filename == 'production.yml' else []
        with patch.dict(policy.os.environ, {}, clear=True), \
                patch.object(policy, 'workflow_runs', side_effect=runs), \
                patch.object(policy, 'read_production_evidence', side_effect=policy.EvidenceUnavailable('missing')), \
                patch.object(policy, 'read_json_artifact', side_effect=policy.EvidenceUnavailable('missing')):
            production = policy.recover_batch('production', True, get, lambda: AT)
            schedule = policy.recover_batch('schedule', True, get, lambda: AT)
        self.assertEqual(production['state'], 'inspection_failed')
        self.assertEqual(schedule['state'], 'dispatched')
        writes = [call.args for call in get.call_args_list if len(call.args) > 1]
        self.assertEqual(writes, [('actions/workflows/schedule-refresh.yml/dispatches', 'POST', {'ref': 'main'})])

    def test_unknown_mutation_is_distinct_from_source_inspection(self):
        self.assertEqual(self.evaluate(reason='production_lock_request_unknown')['state'], 'request_unknown')
        self.assertEqual(self.evaluate(reason='music_source_inspection_unknown')['state'], 'inspection_failed')
        self.assertEqual(self.evaluate(reason='production_lock_busy')['state'], 'blocked_dependency')
        self.assertIsNone(self.evaluate(reason='music_source_transport_failed'))

    def test_block_is_attention_not_healthy_or_user_pause(self):
        self.assertEqual(policy.report_state([self.evaluate()]), 'attention')

    def test_failure_producer_has_fixed_bounded_identity_only(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in failure.DEPLOY_CODE:
                path = root/name; path.parent.mkdir(parents=True, exist_ok=True); path.write_text(name)
            (root/'auth-deployment.json').write_text(json.dumps({'status': 'failed', 'reason': 'Refusing existing directory', 'secret': 'DO-NOT-COPY'}))
            env = {'GITHUB_REPOSITORY': policy.REPO, 'GITHUB_REF': 'refs/heads/main', 'GITHUB_SHA': 'a'*40,
                   'GITHUB_RUN_ID': '42', 'GITHUB_RUN_ATTEMPT': '2'}
            result = failure.build(root, 'deploy', env, AT)
            self.assertEqual(result['reasonCode'], 'production_directory_conflict')
            self.assertNotIn('DO-NOT-COPY', json.dumps(result))
            before = result['codeIdentity']; (root/failure.DEPLOY_CODE[0]).write_text('reviewed fix')
            self.assertNotEqual(failure.identities(result['reasonCode'], root)['codeIdentity'], before)


class FailureEnvelope(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        for name in (*failure.VALIDATION_BASE, 'scripts/monthly_history.py', 'tests/test_monthly_history_weekly.py'):
            path = self.root/name; path.parent.mkdir(parents=True, exist_ok=True); path.write_text(name)
        self.env = {'GITHUB_REPOSITORY': policy.REPO, 'GITHUB_REF': 'refs/heads/main',
                    'GITHUB_SHA': 'a'*40, 'GITHUB_RUN_ID': '42', 'GITHUB_RUN_ATTEMPT': '2',
                    'BATCH_STAGE_OUTCOME': 'failure'}

    def test_no_source_report_still_records_failed_or_cancelled_stage(self):
        for stage, reason in failure.GENERIC_REASONS.items():
            for outcome in ('failure', 'cancelled'):
                with self.subTest(stage=stage, outcome=outcome):
                    result = failure.build(self.root, stage, {**self.env, 'BATCH_STAGE_OUTCOME': outcome}, AT)
                    self.assertEqual(result['reasonCode'], reason)
                    self.assertEqual(result['stageOutcome'], outcome)
                    self.assertEqual(result['classification'], 'unclassified')
                    self.assertEqual(result['retryClass'], 'unknown')

    def test_success_without_failure_does_not_invent_a_failure(self):
        self.assertIsNone(failure.build(self.root, 'prepare', {**self.env, 'BATCH_STAGE_OUTCOME': 'success'}, AT))

    def test_validation_outcome_has_priority_and_relevant_material_identity(self):
        env = {**self.env, 'BATCH_VALIDATION_OUTCOME': 'failure'}
        result = failure.build(self.root, 'prepare', env, AT)
        self.assertEqual(result['reasonCode'], 'production_validation_failed')
        self.assertEqual(result['validationOutcome'], 'failure')
        before = result['codeIdentity']
        catalog = self.root/'catalog/video-catalog.json'; catalog.parent.mkdir(); catalog.write_text('unrelated content')
        self.assertEqual(failure.build(self.root, 'prepare', env, AT)['codeIdentity'], before)
        source = self.root/'src/lib.js'; source.parent.mkdir(); source.write_text('fixed runtime validation')
        source_identity = failure.build(self.root, 'prepare', env, AT)['codeIdentity']
        self.assertNotEqual(source_identity, before)
        source.write_text('second reviewed runtime correction')
        self.assertNotEqual(failure.build(self.root, 'prepare', env, AT)['codeIdentity'], source_identity)
        (self.root/'tests/test_monthly_history_weekly.py').write_text('fixed fixture clock')
        self.assertNotEqual(failure.build(self.root, 'prepare', env, AT)['codeIdentity'], before)

    def test_generated_vendor_and_cache_do_not_change_identity(self):
        before = failure.identities('production_validation_failed', self.root)
        for name in ('auth/vendor/library/source.php', 'scripts/__pycache__/generated.py', 'visuals/dist/generated.js'):
            path = self.root/name; path.parent.mkdir(parents=True, exist_ok=True); path.write_text('generated')
        self.assertEqual(failure.identities('production_validation_failed', self.root), before)

    def test_corrupt_source_preserves_known_failed_stage_without_raw_error(self):
        (self.root/'auth-deployment.json').write_text('SECRET-MALFORMED-DOCUMENT')
        result = failure.build(self.root, 'deploy', self.env, AT)
        self.assertEqual(result['classification'], 'source_invalid')
        self.assertEqual(result['stageOutcome'], 'failure')
        self.assertNotIn('SECRET', json.dumps(result))

    def test_production_finalizers_pass_real_step_outcomes(self):
        import yaml
        workflow = yaml.safe_load((Path(__file__).resolve().parents[1]/'.github/workflows/production.yml').read_text())
        for stage in failure.GENERIC_REASONS:
            steps = workflow['jobs'][stage]['steps']
            finalizer = next(s for s in steps if 'batch_failure_evidence.py' in s.get('run', ''))
            self.assertEqual(finalizer['if'], 'always()')
            self.assertEqual(finalizer['env']['BATCH_STAGE_OUTCOME'], '${{ job.status }}')
            if stage == 'prepare':
                self.assertEqual(finalizer['env']['BATCH_VALIDATION_OUTCOME'], '${{ steps.validation.outcome }}')
                self.assertTrue(any(s.get('id') == 'validation' and 'unittest discover' in s.get('run', '') for s in steps))


class ReportingRetry(unittest.TestCase):
    def error(self, code=502):
        return policy.GitHubAPIError('github_http_error', api_diagnostics={'httpStatus': code, 'rateLimitRemaining': 4996})

    def test_read_502_has_one_bounded_retry(self):
        get = Mock(side_effect=[self.error(), []]); sleep = Mock()
        result = policy.update_incident(get, 'title', 'body', False, False, sleep)
        self.assertEqual(result['reportRetries'], 1)
        self.assertEqual(get.call_count, 2)

    def test_patch_unknown_is_reconciled_without_dispatch_or_second_write(self):
        get = Mock(side_effect=[[{'number': 12, 'title': 'title'}], self.error(), {'body': 'body'}])
        result = policy.update_incident(get, 'title', 'body', True, False, Mock())
        self.assertTrue(result['reconciled'])
        writes = [call for call in get.call_args_list if len(call.args) > 1]
        self.assertEqual(len(writes), 1)
        self.assertEqual(writes[0].args[:2], ('issues/12', 'PATCH'))

    def test_create_unknown_never_blindly_reposts(self):
        get = Mock(side_effect=[[], self.error(), []])
        with self.assertRaises(policy.GitHubAPIError):
            policy.update_incident(get, 'title', 'body', True, False, Mock())
        self.assertEqual(sum(len(call.args)>1 and call.args[1]=='POST' for call in get.call_args_list), 1)

    def test_access_denial_is_not_retried(self):
        get = Mock(side_effect=self.error(403))
        with self.assertRaises(policy.GitHubAPIError):
            policy.update_incident(get, 'title', 'body', True, False, Mock())
        self.assertEqual(get.call_count, 1)

    def test_cache_only_reuses_immutable_archive_bytes(self):
        get = Mock(side_effect=lambda path, **kwargs: b'archive' if kwargs.get('binary') else {})
        client = policy.EvidenceCache(get)
        for _ in range(2):
            client('actions/artifacts/42/zip', binary=True)
            client('git/ref/heads/main')
            client('actions/workflows/albums-daily.yml/runs?per_page=100&page=1')
        self.assertEqual(client.calls, 5)
        self.assertEqual(client.cacheHits, 1)

    def test_shared_budget_cannot_be_bypassed_by_a_new_batch(self):
        get = Mock(return_value={})
        client = policy.EvidenceCache(get, max_calls=2)
        client('git/ref/heads/main'); client('actions/workflows/albums-daily.yml/runs?per_page=100&page=1')
        with self.assertRaises(policy.InspectionError):
            client('actions/workflows/schedule-refresh.yml/runs?per_page=100&page=1')
        self.assertEqual(get.call_count, 2)


if __name__ == '__main__':
    unittest.main()
