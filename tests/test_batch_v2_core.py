"""Durable protocol and trial coverage tests; no network or production effects."""
import copy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import batch_v2_core as core


BASE = datetime(2026, 11, 30, tzinfo=timezone.utc)
CONFIG = {'trialId': 'trial-72h', 'trialBranch': 'experiment/batch-v2-72h',
          'ledgerBranch': 'data/batch-v2-72h', 'createdAt': BASE.isoformat(),
          'codeRevision': 'a' * 64, 'policyRevision': 'b' * 40}


def at(minutes=0, hours=0):
    return BASE + timedelta(hours=hours, minutes=minutes)


def request(batch='capture', hour=0, **kwargs):
    return core.make_request(CONFIG, batch, at(hours=hour), at(5, hour), **kwargs)


def owner(req, run_id=100, run_attempt=1):
    return {'worker': 'isolated-trial', 'runId': run_id, 'runAttempt': run_attempt,
            'codeRevision': req['codeRevision']}


def summary(night=False, **changes):
    value = {'inspectionComplete': True, 'inspectedBatches': 8, 'inspectionErrors': 0,
             'decisionMatches': 8, 'decisionMismatches': 0, 'productionWriteCalls': 0, 'apiCalls': 40,
             'dataAgreement': {'state': 'unavailable' if night else 'match',
                               'chartsCompared': 0 if night else 2, 'rowsCompared': 0 if night else 200}}
    value.update(changes)
    return value


def facts(now=None, **changes):
    value = {'repository': core.REPOSITORY, 'trialId': CONFIG['trialId'],
             'policyRevision': CONFIG['policyRevision'], 'codeRevision': CONFIG['codeRevision'],
             'mainRevision': 'c' * 40, 'observedAt': core.stamp(now or at(20)),
             'historyComplete': True, 'provenanceVerified': True, 'pauseProvenanceVerified': True,
             'globalPaused': False, 'batchPaused': False, 'runs': [], 'outcome': None}
    value.update(changes)
    return value


def run(run_id, minute, status='completed', event='workflow_dispatch', **changes):
    value = {'batch': 'capture', 'sourceKind': 'v1_observation', 'runId': run_id, 'runAttempt': 1,
             'startedAt': core.stamp(at(minute)), 'status': status, 'event': event,
             'dueAt': None, 'requestId': None}
    value.update(changes)
    return value


class Trace:
    def __init__(self, bulk_fixture=False):
        self.ledger = core.new_ledger(CONFIG)
        self.claims = {}
        self.payloads = {}
        self.bulk_fixture = bulk_fixture

    def add(self, event):
        if self.bulk_fixture:
            # Construct a long wire-format fixture once. Public replay validates
            # every transition and hash, including all earlier readback heads.
            record = {'seq': len(self.ledger['events']) + 1, 'prevHash': self.ledger['head'], 'event': event}
            record['hash'] = core.digest(record)
            self.ledger['events'].append(record)
            self.ledger['head'] = record['hash']
        else:
            self.ledger = core.append_event(self.ledger, event, self.ledger['head'])
        if event['type'] == 'received':
            self.claims[event['requestId']] = self.ledger['head']
        return event

    def event(self, req, stage, when, who=None, attempt=1, evidence=None, reason=None):
        return self.add(core.make_event(req, stage, when, owner=who, attempt=attempt,
                                       evidence=evidence, reason=reason))

    def start(self, req, who=None, when=None):
        who = who or owner(req)
        when = when or core.clock(req['createdAt'])
        self.event(req, 'requested', when)
        self.event(req, 'received', when, who)
        self.execute(req, who, when)
        return who

    def guard(self, req, when):
        return {'guardScope': 'trial_ledger', 'ledgerHead': self.ledger['head'],
                'historyComplete': True, 'provenanceVerified': True, 'checkedAt': core.stamp(when),
                'globalPaused': False, 'batchPaused': False,
                'policyRevision': req['policyRevision'], 'codeRevision': req['codeRevision']}

    def execute(self, req, who, when, attempt=1, **proof_changes):
        proof = {'claimHead': self.claims[req['requestId']], 'guard': self.guard(req, when)}
        proof.update(proof_changes)
        return self.event(req, 'executing', when, who, attempt, evidence=proof)

    def collected_proof(self, req, who, when, parent_summary=None):
        payload = core.digest({'requestId': req['requestId'], 'actualContent': 'fixture'})
        value = dict(core.evidence_identity(req, who), observedAt=core.stamp(when), payloadSha256=payload,
                     requiredSources=req['requiredSources'], sources={name: {
                         'state': 'complete', 'sourceAt': req['dueAt'], 'sha256': core.digest({'name': name}),
                         **({'count': 100} if req['batch'] == 'capture' else {})}
                         for name in req['requiredSources']})
        if req['batch'] == 'inspection':
            value['summary'] = parent_summary or summary()
        return value

    def collect(self, req, who, when, parent_summary=None, **changes):
        proof = self.collected_proof(req, who, when, parent_summary)
        proof.update(changes)
        event = self.event(req, 'collected', when, who, evidence=proof)
        self.payloads[req['requestId']] = proof['payloadSha256']
        return event

    def output(self, req, who, when, **changes):
        payload = self.payloads[req['requestId']]
        proof = dict(core.evidence_identity(req, who), payloadSha256=payload,
                     readbackSha256=payload, readbackAt=core.stamp(when), allSourcesComplete=True)
        proof.update(changes)
        return self.event(req, 'output_verified', when, who, evidence=proof)

    def cycle(self, hour=0, verified_cycle=True, parent_summary=None):
        parent = request('inspection', hour)
        who = self.start(parent, owner(parent, 1000 + hour), at(5, hour))
        active = core.due_slot('capture', at(hours=hour)) is not None
        child = None
        if active:
            child = request('capture', hour, parent_request_id=parent['requestId'])
            self.start(child, who, at(5, hour))
            self.collect(child, who, at(6, hour))
        self.collect(parent, who, at(6, hour), parent_summary or summary(night=not active))
        if child:
            self.output(child, who, at(7, hour))
        self.output(parent, who, at(7, hour))
        if child and verified_cycle:
            self.event(parent, 'cycle_verified', at(8, hour), who, evidence={
                'liveCaptureRequestId': child['requestId'], 'ledgerReadbackHead': self.ledger['head'],
                'plannedBatches': list(core.BATCHES)})
        return parent, child


class JournalTests(unittest.TestCase):
    def test_exact_replay_is_idempotent_but_conflicting_payload_is_not(self):
        trace, req = Trace(), request()
        event = trace.event(req, 'requested', at(5))
        self.assertEqual(core.append_event(trace.ledger, event, 'stale-retry'), trace.ledger)
        changed = copy.deepcopy(event)
        changed['request']['createdAt'] = core.stamp(at(6))
        with self.assertRaisesRegex(core.Conflict, 'payload_conflict'):
            core.append_event(trace.ledger, changed, trace.ledger['head'])
        changed_request = dict(req, sourceKind='simulated_replay')
        with self.assertRaisesRegex(core.InvalidEvidence, 'request_payload_conflict'):
            core.validate_request(changed_request, CONFIG)

    def test_two_owners_share_only_one_committed_claim(self):
        trace, req = Trace(), request()
        trace.event(req, 'requested', at(5))
        old = trace.ledger
        first = core.make_event(req, 'received', at(5), owner=owner(req, 1))
        second = core.make_event(req, 'received', at(5), owner=owner(req, 2))
        committed = core.append_event(old, first, old['head'])
        core.append_event(old, second, old['head'])  # An uncommitted competing proposal is possible.
        with self.assertRaisesRegex(core.Conflict, 'stale_journal_head'):
            core.append_event(committed, second, old['head'])
        with self.assertRaisesRegex(core.InvalidEvidence, 'claim_already_owned'):
            core.append_event(committed, second, committed['head'])
        self.assertEqual(core.materialize(committed)[req['requestId']]['owner']['runId'], 1)

    def test_crash_at_each_phase_replays_without_repeating_execution(self):
        trace, req = Trace(), request()
        who = trace.start(req)
        trace.collect(req, who, at(6))
        trace.output(req, who, at(7))
        for count, expected in enumerate(('requested', 'received', 'executing', 'collected', 'output_verified'), 1):
            with self.subTest(expected=expected):
                prefix = copy.deepcopy(trace.ledger)
                prefix['events'] = prefix['events'][:count]
                prefix['head'] = prefix['events'][-1]['hash']
                restarted = json.loads(json.dumps(prefix))
                self.assertEqual(core.materialize(restarted)[req['requestId']]['stage'], expected)
                self.assertEqual(core.append_event(restarted, restarted['events'][-1]['event'], 'old'), restarted)
        changed = core.make_event(req, 'executing', at(8), owner=who,
                                  evidence={'claimHead': trace.claims[req['requestId']], 'guard': trace.guard(req, at(8))})
        with self.assertRaises(core.Conflict):
            core.append_event(trace.ledger, changed, trace.ledger['head'])

    def test_corrupt_chain_forged_event_identity_and_backwards_clock_fail_closed(self):
        trace, req = Trace(), request()
        trace.event(req, 'requested', at(5))
        broken = copy.deepcopy(trace.ledger)
        broken['events'][0]['event']['at'] = core.stamp(at(4))
        with self.assertRaisesRegex(core.InvalidEvidence, 'journal_chain_corrupt'):
            core.materialize(broken)
        forged = core.make_event(req, 'received', at(5), owner=owner(req))
        forged['eventId'] = 'ev_arbitrary'
        with self.assertRaisesRegex(core.InvalidEvidence, 'event_key_mismatch'):
            core.append_event(trace.ledger, forged, trace.ledger['head'])
        earlier = request('inspection')
        with self.assertRaisesRegex(core.InvalidEvidence, 'clock_backwards'):
            trace.event(earlier, 'requested', at(4))

    def test_foreign_out_of_order_and_late_receipts_do_not_authorize_execution(self):
        trace, req = Trace(), request()
        with self.assertRaisesRegex(core.InvalidEvidence, 'receipt_without_request'):
            trace.event(req, 'received', at(5), owner(req))
        trace.event(req, 'requested', at(5))
        wrong = core.make_event(req, 'received', at(5), owner=owner(req))
        wrong['operationId'] = 'op_' + 'f' * 64
        with self.assertRaisesRegex(core.InvalidEvidence, 'foreign_event'):
            trace.add(wrong)
        trace.event(req, 'received', at(65), owner(req))
        with self.assertRaisesRegex(core.InvalidEvidence, 'slot_changed_or_night_pause'):
            trace.execute(req, owner(req), at(65))
        self.assertEqual(core.materialize(trace.ledger)[req['requestId']]['stage'], 'received')

    def test_execution_needs_original_claim_and_fresh_durable_readback(self):
        trace, req = Trace(), request()
        trace.event(req, 'requested', at(5))
        who = owner(req)
        trace.event(req, 'received', at(5), who)
        original_head = trace.ledger['head']
        with self.assertRaisesRegex(core.InvalidEvidence, 'unpersisted_claim'):
            trace.execute(req, who, at(5), claimHead='0' * 64)
        parent = request('inspection')
        trace.event(parent, 'requested', at(5))
        stale_guard = dict(trace.guard(req, at(5)), ledgerHead=original_head)
        with self.assertRaisesRegex(core.InvalidEvidence, 'stale_claim_readback'):
            trace.execute(req, who, at(5), guard=stale_guard)
        trace.execute(req, who, at(5))

    def test_unknown_never_expires_to_failure_and_does_not_block_next_slot(self):
        trace, old = Trace(), request()
        trace.event(old, 'requested', at(5))
        trace.event(old, 'delivery_unknown', at(6), evidence={'phase': 'request'})
        status = core.trial_status(trace.ledger, at(hours=300))
        self.assertIn(old['requestId'], status['deliveryUnknownRequests'])
        self.assertEqual(status['failureCount'], 0)
        with self.assertRaises(core.InvalidEvidence):
            trace.event(old, 'failed', at(20), reason='ttl_expired', evidence={'definitive': True})
        later = request(hour=1)
        decision = core.plan(later, facts(at(20, 1)), at(20, 1), trace.ledger)
        self.assertEqual(decision['decision'], 'would_dispatch')
        trace.start(later, owner(later, 101), at(5, 1))
        self.assertEqual(core.materialize(trace.ledger)[old['requestId']]['stage'], 'delivery_unknown')

    def test_unknown_request_only_resolves_against_its_exact_event(self):
        trace, req = Trace(), request()
        trace.event(req, 'requested', at(5))
        unknown = trace.event(req, 'delivery_unknown', at(6), evidence={'phase': 'request'})
        with self.assertRaisesRegex(core.InvalidEvidence, 'claim_already_owned_or_unknown'):
            trace.event(req, 'received', at(7), owner(req), evidence={'resolvesUnknownEventId': 'ev_foreign'})
        trace.event(req, 'received', at(7), owner(req), evidence={'resolvesUnknownEventId': unknown['eventId']})
        state = core.materialize(trace.ledger)[req['requestId']]
        self.assertEqual(state['resolvedUnknownEvents'], [unknown['eventId']])
        self.assertEqual(state['unknownEvents'], [unknown['eventId']])

    def test_unknown_claim_execution_and_output_each_need_exact_phase_proof(self):
        trace, req = Trace(), request()
        who = owner(req)
        trace.event(req, 'requested', at(5))
        trace.event(req, 'received', at(5), who)
        claim = trace.event(req, 'delivery_unknown', at(6), who, evidence={'phase': 'claim'})
        with self.assertRaisesRegex(core.InvalidEvidence, 'unpersisted_claim'):
            trace.execute(req, who, at(7))
        trace.execute(req, who, at(7), resolvesUnknownEventId=claim['eventId'])
        execution = trace.event(req, 'delivery_unknown', at(8), who, evidence={'phase': 'execution'})
        with self.assertRaisesRegex(core.InvalidEvidence, 'collection_before_execution'):
            trace.collect(req, who, at(9))
        trace.collect(req, who, at(9), resolvesUnknownEventId=execution['eventId'])
        output = trace.event(req, 'delivery_unknown', at(10), who, evidence={'phase': 'output'})
        self.assertEqual(len({claim['eventId'], execution['eventId'], output['eventId']}), 3)
        with self.assertRaisesRegex(core.InvalidEvidence, 'output_before_collection'):
            trace.output(req, who, at(11))
        trace.output(req, who, at(11), resolvesUnknownEventId=output['eventId'])
        state = core.materialize(trace.ledger)[req['requestId']]
        self.assertEqual(state['resolvedUnknownEvents'], state['unknownEvents'])
        self.assertEqual(len(state['unknownEvents']), 3)

    def test_retry_preserves_first_failure_and_all_failed_attempts(self):
        trace, req = Trace(), request()
        who = trace.start(req)
        first = trace.event(req, 'failed', at(6), who, evidence={'definitive': True}, reason='source_500')
        who2 = owner(req, run_attempt=2)
        with self.assertRaisesRegex(core.InvalidEvidence, 'claim_cooldown'):
            trace.event(req, 'received', at(19), who2, attempt=2)
        trace.event(req, 'received', at(20), who2, attempt=2)
        trace.execute(req, who2, at(20), attempt=2)
        trace.event(req, 'failed', at(21), who2, attempt=2, evidence={'definitive': True}, reason='source_parse')
        with self.assertRaisesRegex(core.InvalidEvidence, 'claim_retry_budget'):
            trace.event(req, 'received', at(40), owner(req, run_attempt=3), attempt=3)
        status = core.trial_status(trace.ledger, at(40))
        self.assertEqual(status['failureCount'], 2)
        self.assertEqual(status['firstFailures'][0]['eventId'], first['eventId'])
        self.assertEqual([x['reason'] for x in status['failureEvents']], ['source_500', 'source_parse'])

    def test_collection_requires_both_current_complete_sources_and_same_owner(self):
        trace, req = Trace(), request()
        who = trace.start(req)
        proof = trace.collected_proof(req, who, at(6))
        mutations = [lambda x: x['sources'].pop('melon_hot100'),
                     lambda x: x['sources']['melon_hot100'].update(count=99),
                     lambda x: x['sources']['melon_hot100'].update(sourceAt=core.stamp(at(hours=-1))),
                     lambda x: x.update(kind='v1_observation'),
                     lambda x: x.update(runId=999), lambda x: x.update(productionPublished=True)]
        for mutate in mutations:
            with self.subTest(mutation=mutate):
                bad = copy.deepcopy(proof)
                mutate(bad)
                with self.assertRaises(core.InvalidEvidence):
                    trace.event(req, 'collected', at(6), who, evidence=bad)
        trace.collect(req, who, at(6))
        for changes in ({'readbackSha256': '0' * 64}, {'allSourcesComplete': False},
                        {'readbackAt': core.stamp(at(5))}, {'scope': 'v1_production'}):
            with self.subTest(changes=changes), self.assertRaises(core.InvalidEvidence):
                trace.output(req, who, at(7), **changes)
        trace.output(req, who, at(7))

    def test_real_trial_and_replay_are_distinct_and_replay_does_not_start_clock(self):
        trace, req = Trace(), request(source_kind='simulated_replay')
        who = trace.start(req)
        trace.collect(req, who, at(6))
        trace.output(req, who, at(7))
        status = core.trial_status(trace.ledger, at(8))
        self.assertEqual(status['liveCaptureOutputs'], 0)
        self.assertIsNone(status['firstVerifiedCycleAt'])
        self.assertFalse(status['readyForCutover'])

    def test_pause_grace_slot_and_current_policy_are_rechecked_before_start(self):
        req = request()
        trace = Trace()
        trace.event(req, 'requested', at(5))
        trace.event(req, 'received', at(5), owner(req))
        for field, value, reason in [('globalPaused', True, 'paused'), ('batchPaused', None, 'pause_state_unknown'),
                                     ('policyRevision', 'd' * 40, 'policy_changed')]:
            with self.subTest(field=field), self.assertRaisesRegex(core.InvalidEvidence, reason):
                trace.execute(req, owner(req), at(5), guard=dict(trace.guard(req, at(5)), **{field: value}))
        early = core.make_request(CONFIG, 'capture', at(), at())
        with self.assertRaisesRegex(core.InvalidEvidence, 'grace'):
            core.execution_guard(early, trace.guard(early, at(4)), at(4))
        guard = trace.guard(req, at(5))
        self.assertEqual(core.execution_guard(req, guard, at(6))['checkedAt'], core.stamp(at(5)))


class PlannerTests(unittest.TestCase):
    def assert_blocked(self, values, reason, req=None, when=None):
        result = core.plan(req or request(), values, when or at(20))
        self.assertEqual(result['decision'], 'blocked', result)
        self.assertEqual(result['reason'], reason)
        self.assertFalse(result['authorizesProduction'])
        self.assertFalse(result['authorizesTrial'])
        return result

    def test_incomplete_corrupt_or_changed_policy_cannot_dispatch(self):
        for changes, reason in [({'historyComplete': False}, 'incomplete_history'),
                                ({'provenanceVerified': False}, 'untrusted_facts'),
                                ({'policyRevision': 'd' * 40}, 'policy_changed'),
                                ({'mainRevision': None}, 'main_revision_unknown'),
                                ({'batchPaused': None}, 'pause_state_unknown'),
                                ({'pauseProvenanceVerified': False}, 'pause_state_unknown')]:
            with self.subTest(changes=changes):
                self.assert_blocked(facts(**changes), reason)
        bad = dict(request(), sourceKind='v1_observation')
        self.assert_blocked(facts(), 'request_payload_conflict', bad)

    def test_pause_night_and_grace_do_not_invent_inspection_history(self):
        self.assert_blocked(facts(globalPaused=True, historyComplete=False, provenanceVerified=False), 'paused')
        night = at(12, 16)  # 01:12 KST
        descriptor = core.make_plan_request(CONFIG, 'capture', night)
        self.assertIsNone(descriptor['dueAt'])
        decision = core.plan(descriptor, facts(night, historyComplete=False, provenanceVerified=False), night)
        self.assertEqual((decision['decision'], decision['reason']), ('no_op', 'night_pause_or_not_due'))
        early = core.make_plan_request(CONFIG, 'capture', at(4))
        self.assert_blocked(facts(at(4), historyComplete=False, provenanceVerified=False), 'grace', early, at(4))
        with self.assertRaisesRegex(core.InvalidEvidence, 'foreign_request'):
            core.validate_request(descriptor, CONFIG)
        self.assertEqual(core.plan(request(), facts(at(20, 1)), at(20, 1))['reason'], 'slot_changed')

    def test_active_attempt_and_future_or_duplicate_history_fail_closed(self):
        self.assert_blocked(facts(runs=[run(1, -60, 'in_progress')]), 'active')
        self.assert_blocked(facts(runs=[run(1, 23)]), 'future_run')
        self.assert_blocked(facts(runs=[run(1, -20), run(1, -20)]), 'duplicate_run_provenance')
        self.assert_blocked(facts(runs=[run(1, -20, event=None)]), 'invalid_run_provenance')

    def test_cooldown_and_rolling_budget_use_attempt_start_and_dispatch_events(self):
        self.assert_blocked(facts(runs=[run(1, 10, event='schedule')]), 'cooldown')
        # A 15-minute exact boundary is outside cooldown. Schedules consume no retry budget.
        scheduled = [run(1, 5, event='schedule'), run(2, -10, event='schedule')]
        self.assertEqual(core.plan(request(), facts(runs=scheduled), at(20))['decision'], 'would_dispatch')
        self.assert_blocked(facts(runs=[run(1, 0), run(2, -10)]), 'retry_budget')
        boundary = [run(1, 0), run(2, -40)]  # Exactly 60 minutes is outside rolling hour.
        self.assertEqual(core.plan(request(), facts(runs=boundary), at(20))['decision'], 'would_dispatch')

    def test_unknown_is_bound_to_one_slot_and_never_relabels_as_v2_receipt(self):
        old = run(1, -60, 'delivery_unknown', dueAt=core.stamp(at(hours=-1)))
        self.assertEqual(core.plan(request(), facts(runs=[old]), at(20))['decision'], 'would_dispatch')
        current = dict(old, dueAt=request()['dueAt'])
        self.assert_blocked(facts(runs=[current]), 'delivery_unknown')
        ledger = core.new_ledger(CONFIG)
        core.plan(request(), facts(runs=[current]), at(20), ledger)
        self.assertEqual(ledger['events'], [])

    def test_verified_outcome_requires_real_source_readback_and_scope(self):
        outcome = {'scope': 'v1_artifact', 'sourceKind': 'v1_observation', 'provenanceVerified': True,
                   'allSourcesComplete': True, 'dueAt': request()['dueAt'],
                   'readbackVerified': True, 'readbackAt': core.stamp(at(10))}
        result = core.plan(request(), facts(outcome=outcome), at(20))
        self.assertEqual(result['reason'], 'verified_outcome')
        self.assertEqual(result['outcomeScope'], 'v1_artifact')
        self.assertFalse(result['publicationVerified'])
        self.assertFalse(result['currentHealthVerified'])
        simulated = dict(outcome, scope='trial_artifact', sourceKind='simulated_replay')
        self.assert_blocked(facts(outcome=simulated), 'simulated_outcome_not_observation')
        spoofed = dict(outcome, sourceKind='trial_live')
        self.assert_blocked(facts(outcome=spoofed), 'outcome_scope_conflict')
        partial = dict(outcome, allSourcesComplete=False)
        self.assertEqual(core.plan(request(), facts(outcome=partial), at(20))['decision'], 'would_dispatch')

    def test_all_eight_batches_have_explicit_slot_or_revision_provenance(self):
        for batch in core.BATCHES:
            with self.subTest(batch=batch):
                descriptor = core.make_plan_request(CONFIG, batch, at(20), target_revision='c' * 40)
                result = core.plan(descriptor, facts(), at(20))
                self.assertEqual(result['decision'], 'would_dispatch', result)
                self.assertFalse(result['authorizesProduction'])
                self.assertFalse(result['authorizesTrial'])
                if batch == 'production':
                    self.assertEqual(descriptor['eventSource'], 'main_revision')
                    self.assertEqual(descriptor['clockRole'], 'evidence_window_start')
        prod = core.make_plan_request(CONFIG, 'production', at(20), target_revision='d' * 40)
        self.assert_blocked(facts(), 'production_revision_changed', prod)

    def test_production_failure_and_lock_unknown_guards_are_preserved(self):
        prod = core.make_plan_request(CONFIG, 'production', at(20), target_revision='c' * 40)
        for state in ('blocked_permanent', 'blocked_dependency', 'request_unknown', 'inspection_failed'):
            with self.subTest(state=state):
                self.assert_blocked(facts(recoveryBlock={'state': state, 'reasonCode': 'verified_failure',
                                                        'provenanceVerified': True}), state, prod)


class TrialWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        trace = Trace(bulk_fixture=True)
        for hour in range(73):
            trace.cycle(hour)
        cls.full = trace.ledger
        core.materialize(cls.full)

    def test_complete_fixed_window_requires_all_hourly_parents_and_active_cycles(self):
        result = core.trial_status(self.full, at(8, 72))
        self.assertEqual(result['firstVerifiedCycleAt'], core.stamp(at(8)))
        self.assertEqual(result['windowEndsAt'], core.stamp(at(8, 72)))
        self.assertEqual(result['expectedInspectionSlots'], 73)
        self.assertEqual(result['expectedCaptureSlots'], 55)
        self.assertEqual(result['verifiedInspectionOutputs'], 73)
        self.assertEqual(result['liveCaptureOutputs'], 55)
        self.assertTrue(result['observationCoverageComplete'])
        self.assertTrue(result['observationWindowComplete'])
        self.assertFalse(result['readyForCutover'])
        self.assertFalse(result['existingSevenDayEvaluationChanged'])
        self.assertFalse(result['productionWritesExternallyVerified'])
        self.assertEqual(result['productionActionsAuthorized'], 0)

    def test_missing_night_inspection_cannot_hide_behind_complete_capture(self):
        trace = Trace(bulk_fixture=True)
        for hour in range(73):
            if hour != 16:  # 01:00 KST, intentionally no live capture due.
                trace.cycle(hour)
        result = core.trial_status(trace.ledger, at(8, 72))
        self.assertEqual(result['missingCaptureSlots'], [])
        self.assertEqual(result['missingCycleSlots'], [])
        self.assertEqual(result['missingInspectionSlots'], [core.stamp(at(hours=16))])
        self.assertFalse(result['observationWindowComplete'])

    def test_crash_after_final_outputs_still_requires_final_cycle_proof(self):
        prefix = copy.deepcopy(self.full)
        self.assertEqual(prefix['events'][-1]['event']['type'], 'cycle_verified')
        prefix['events'].pop()
        prefix['head'] = prefix['events'][-1]['hash']
        result = core.trial_status(prefix, at(8, 72))
        self.assertEqual(result['missingCaptureSlots'], [])
        self.assertEqual(result['missingInspectionSlots'], [])
        self.assertEqual(result['missingCycleSlots'], [core.stamp(at(hours=72))])
        self.assertFalse(result['observationWindowComplete'])

    def test_every_unfinished_stage_is_visible_and_not_only_unknown(self):
        trace = Trace()
        trace.cycle()
        for stage in ('requested', 'received', 'executing', 'collected'):
            with self.subTest(stage=stage):
                pending = Trace()
                pending.ledger = copy.deepcopy(trace.ledger)
                req = request('inspection', 1)
                who = owner(req, 1001)
                pending.event(req, 'requested', at(5, 1))
                if stage != 'requested':
                    pending.event(req, 'received', at(5, 1), who)
                if stage in {'executing', 'collected'}:
                    pending.execute(req, who, at(5, 1))
                if stage == 'collected':
                    pending.collect(req, who, at(6, 1))
                result = core.trial_status(pending.ledger, at(8, 72))
                self.assertEqual(result['unresolvedStages'][req['requestId']], stage)
                self.assertFalse(result['observationWindowComplete'])

    def test_partial_comparison_and_failure_are_preserved_in_trial_verdict(self):
        trace = Trace()
        bad = summary(decisionMatches=7, decisionMismatches=1,
                      dataAgreement={'state': 'unavailable', 'chartsCompared': 0, 'rowsCompared': 0})
        trace.cycle(parent_summary=bad)
        result = core.trial_status(trace.ledger, at(8))
        self.assertEqual(result['firstVerifiedCycleAt'], core.stamp(at(8)))
        self.assertEqual(result['comparisonProblems'][0]['reasons'], ['decision_mismatch', 'data_unavailable'])
        self.assertFalse(result['observationWindowComplete'])

    def test_material_epoch_never_resets_original_clock_or_erases_failures(self):
        trace = Trace()
        trace.cycle()
        req = request('inspection', 1)
        who = trace.start(req, owner(req, 1001), at(5, 1))
        trace.event(req, 'failed', at(6, 1), who, evidence={'definitive': True}, reason='api_budget_exhausted')
        epoch = core.make_epoch_event(CONFIG, 'revision-2', 'd' * 64, CONFIG['policyRevision'], at(7, 1))
        trace.add(epoch)
        result = core.trial_status(trace.ledger, at(8, 72))
        self.assertEqual(result['firstVerifiedCycleAt'], core.stamp(at(8)))
        self.assertEqual(result['windowEndsAt'], core.stamp(at(8, 72)))
        self.assertEqual(result['failureCount'], 1)
        self.assertTrue(result['materialChangeAfterStart'])
        self.assertFalse(result['observationWindowComplete'])
        stale = request('inspection', 2)
        with self.assertRaisesRegex(core.InvalidEvidence, 'request_epoch_changed'):
            trace.event(stale, 'requested', at(5, 2))

    def test_empty_or_night_only_trial_does_not_claim_started_or_healthy(self):
        empty = core.trial_status(core.new_ledger(CONFIG), at(8))
        self.assertIsNone(empty['firstVerifiedCycleAt'])
        self.assertFalse(empty['observationWindowComplete'])
        trace = Trace()
        trace.cycle(16)
        night = core.trial_status(trace.ledger, at(8, 16))
        self.assertIsNone(night['firstVerifiedCycleAt'])
        self.assertEqual(night['verifiedInspectionOutputs'], 1)
        self.assertEqual(night['liveCaptureOutputs'], 0)

    def test_grace_boundary_does_not_create_premature_missing_hour(self):
        trace = Trace()
        trace.cycle()
        early = core.trial_status(trace.ledger, at(4, 1))
        eligible = core.trial_status(trace.ledger, at(5, 1))
        self.assertEqual(early['missingInspectionSlots'], [])
        self.assertEqual(eligible['missingInspectionSlots'], [core.stamp(at(hours=1))])


if __name__ == '__main__':
    unittest.main()
