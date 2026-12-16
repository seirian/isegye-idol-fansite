"""Direct-PC policy and failure contracts. No credentials or real network calls."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
import importlib.util
import json
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('history_pc_under_test', ROOT/'scripts/album_history_local.py')
local = importlib.util.module_from_spec(spec)
spec.loader.exec_module(local)
COMMIT = 'a'*40
AT = datetime(2026,12,16,1,0,tzinfo=timezone.utc)  # 10:00 KST
APPROVAL = 'sha256:'+'1'*64


def audit_doc():
    return {'schemaVersion':4, 'transport':'operator_pc_direct', 'mode':'audit', 'status':'audit_ready',
            'commit':COMMIT, 'remoteWrites':False, 'lockCreated':False, 'accountStoreAccessed':False,
            'operationId':'a'*32, 'sourceBundleDigest':'sha256:'+'b'*64,
            'checkedAt':AT.isoformat(), 'finishedAt':(AT+timedelta(seconds=60)).isoformat(),
            'evidence':{'commit':COMMIT, 'beforeSha256':'1'*64, 'candidateSha256':'2'*64,
                        'manifestSha256':'3'*64,
                        'stats':{'conflicts':0, 'addedPoints':288, 'replacedErrorPoints':0}}}


def controls():
    return {'/git/ref/heads/main':{'object':{'sha':COMMIT}},
            '/actions/variables?per_page=100':{'total_count':0,'variables':[]},
            '/environments/production/variables?per_page=100':{'total_count':0,'variables':[]},
            '/environments/production':{'name':'production','protection_rules':[], 'deployment_branch_policy':None},
            **{f'/actions/runs?status={s}&per_page=100':{'total_count':0,'workflow_runs':[]} for s in local.ACTIVE}}


class Policy(unittest.TestCase):
    def test_no_cloud_reservation_or_ci_id_in_cli(self):
        args = local.parser().parse_args(['audit','--expected-main',COMMIT,'--sources','cache'])
        self.assertFalse(hasattr(args,'reservation'))
        self.assertFalse(hasattr(args,'ci_run'))
        self.assertFalse(args.approve_publish)

    def test_readonly_policy_checks_have_no_run_creation(self):
        data = controls(); reader = Mock(side_effect=data.__getitem__)
        self.assertEqual(local.check_controls(reader, COMMIT)['activeAndQueuedRuns'],0)
        self.assertEqual(reader.call_count,9)

    def test_main_change_stops(self):
        data = controls(); data['/git/ref/heads/main']['object']['sha']='c'*40
        with self.assertRaises(local.Stop): local.check_controls(data.__getitem__,COMMIT)

    def test_paused_in_either_scope_stops(self):
        for endpoint in ('/actions/variables?per_page=100','/environments/production/variables?per_page=100'):
            data=controls();data[endpoint]={'total_count':1,'variables':[{'name':'PRODUCTION_PAUSED','value':'TRUE'}]}
            with self.subTest(endpoint=endpoint),self.assertRaises(local.Stop):
                local.check_controls(data.__getitem__,COMMIT)

    def test_incomplete_variable_inventory_stops(self):
        data=controls();data['/actions/variables?per_page=100']['total_count']=1
        with self.assertRaises(local.Stop):local.check_controls(data.__getitem__,COMMIT)

    def test_environment_reviewer_wait_or_custom_rule_is_not_bypassed(self):
        for kind in ('required_reviewers','wait_timer','custom_deployment_protection_rule'):
            data=controls();data['/environments/production']['protection_rules']=[{'type':kind}]
            with self.subTest(kind=kind),self.assertRaises(local.Stop):
                local.check_controls(data.__getitem__,COMMIT)

    def test_missing_environment_protection_inventory_stops(self):
        data=controls();del data['/environments/production']['protection_rules']
        with self.assertRaises(local.Stop):local.check_controls(data.__getitem__,COMMIT)

    def test_exact_main_environment_branch_policy(self):
        data=controls();data['/environments/production']['protection_rules']=[{'type':'branch_policy'}]
        data['/environments/production']['deployment_branch_policy']={
            'protected_branches':False,'custom_branch_policies':True}
        endpoint='/environments/production/deployment-branch-policies?per_page=100'
        data[endpoint]={'total_count':1,'branch_policies':[{'name':'main','type':'branch'}]}
        local.check_controls(data.__getitem__,COMMIT)
        data[endpoint]['branch_policies'][0]['type']='tag'
        with self.assertRaises(local.Stop):local.check_controls(data.__getitem__,COMMIT)

    def test_protected_main_branch_policy(self):
        data=controls();data['/environments/production']['protection_rules']=[{'type':'branch_policy'}]
        data['/environments/production']['deployment_branch_policy']={
            'protected_branches':True,'custom_branch_policies':False}
        data['/branches/main']={'name':'main','protected':True}
        local.check_controls(data.__getitem__,COMMIT)
        data['/branches/main']['protected']=False
        with self.assertRaises(local.Stop):local.check_controls(data.__getitem__,COMMIT)

    def test_orphan_branch_protection_rule_refused(self):
        data=controls();data['/environments/production']['protection_rules']=[{'type':'branch_policy'}]
        with self.assertRaises(local.Stop):local.check_controls(data.__getitem__,COMMIT)

    def test_all_five_active_states_block(self):
        for state in local.ACTIVE:
            data=controls();data[f'/actions/runs?status={state}&per_page=100']={
                'total_count':1,'workflow_runs':[{'id':7}]}
            with self.subTest(state=state),self.assertRaises(local.Stop):
                local.check_controls(data.__getitem__,COMMIT)

    def test_unavailable_safety_api_is_not_permission_to_proceed(self):
        with self.assertRaises(OSError):local.check_controls(Mock(side_effect=OSError('offline')),COMMIT)

    def test_no_unlisted_endpoint_or_dispatch_in_reader(self):
        repair=Mock();repair.API='fixed'
        with patch.object(local,'backend',return_value=(repair,None,None)):
            reader=local.Reader('not-a-real-token')
            for path in ('/actions/workflows/x/dispatches','/user','https://evil.example','/git/ref/heads/main/other'):
                with self.subTest(path=path),self.assertRaises(local.Stop):reader(path)
            repair.request.assert_not_called()

    def test_reader_has_bounded_total_requests(self):
        repair=Mock();repair.API='fixed'
        with patch.object(local,'backend',return_value=(repair,None,None)):
            reader=local.Reader('synthetic',maximum=1)
            reader('/git/ref/heads/main')
            with self.assertRaises(local.Stop):reader('/git/ref/heads/main')


class TimeAndApproval(unittest.TestCase):
    def test_daytime_and_night_boundary(self):
        self.assertTrue(local.allowed_time(AT))
        night=datetime(2026,12,15,16,0,tzinfo=timezone.utc)
        self.assertFalse(local.allowed_time(night))
        self.assertEqual(local.remaining(night),0)
        self.assertEqual(local.remaining(night-timedelta(minutes=1)),60)

    def test_monotonic_budget_not_renewed_by_clock_rollback(self):
        ticks=[10]
        gate=local.Gate(Mock(),COMMIT,now_fn=lambda:AT,monotonic=lambda:ticks[0])
        ticks[0]=911
        with self.assertRaises(local.Stop):gate.time_ok()

    def test_clock_jump_stops(self):
        gate=local.Gate(Mock(),COMMIT,now_fn=lambda:AT,monotonic=lambda:0)
        gate.now_fn=lambda:AT+timedelta(minutes=2)
        with self.assertRaises(local.Stop):gate.time_ok()

    def test_exact_report_without_reservation_is_accepted(self):
        raw=local.encoded(audit_doc()); expected='sha256:'+local.digest(raw)
        self.assertEqual(local.review_local_audit(raw,expected,COMMIT,AT+timedelta(hours=1))['status'],'audit_ready')

    def test_old_reservation_schema_not_reused(self):
        doc=audit_doc();doc['schemaVersion']=3
        raw=local.encoded(doc)
        with self.assertRaises(local.Stop):local.review_local_audit(raw,'sha256:'+local.digest(raw),COMMIT,AT+timedelta(hours=1))

    def test_expired_future_and_different_main_refused(self):
        raw=local.encoded(audit_doc());expected='sha256:'+local.digest(raw)
        for at,commit in ((AT+timedelta(days=2),COMMIT),(AT-timedelta(minutes=1),COMMIT),
                          (AT+timedelta(hours=1),'c'*40)):
            with self.subTest(at=at,commit=commit),self.assertRaises(local.Stop):
                local.review_local_audit(raw,expected,commit,at)

    def test_wrong_digest_refused(self):
        with self.assertRaises(local.Stop):local.review_local_audit(local.encoded(audit_doc()),APPROVAL,COMMIT,AT)

    def test_report_with_remote_write_cannot_approve(self):
        doc=audit_doc();doc['remoteWrites']=True
        raw=local.encoded(doc)
        with self.assertRaises(local.Stop):local.review_local_audit(raw,'sha256:'+local.digest(raw),COMMIT,AT+timedelta(hours=1))

    def test_one_audit_claim_survives_new_invocation(self):
        with tempfile.TemporaryDirectory() as folder:
            local.claim_audit(Path(folder),APPROVAL,'a'*32)
            with self.assertRaises(FileExistsError):local.claim_audit(Path(folder),APPROVAL,'b'*32)
            self.assertEqual(len(list((Path(folder)/'claims').glob('*.json'))),1)


class JournalsAndReads(unittest.TestCase):
    def test_journal_persists_before_final_report_and_write_flag_is_sticky(self):
        with tempfile.TemporaryDirectory() as folder:
            report=local.Journal(Path(folder),'apply',COMMIT)
            self.assertTrue(report.events.is_file())
            self.assertFalse((report.folder/local.REPORT).exists())
            report.update(remoteWrites=True,stage='mutating')
            report.update(remoteWrites=False)
            report['remoteWrites']=False
            path,sha=report.finish()
            raw=path.read_bytes()
            self.assertTrue(json.loads(raw)['remoteWrites'])
            self.assertEqual(sha,'sha256:'+local.digest(raw))

    def test_interrupted_journal_is_not_success(self):
        with tempfile.TemporaryDirectory() as folder:
            local.Journal(Path(folder),'apply',COMMIT)
            with patch('builtins.print') as output:local.local_status(Path(folder))
            doc=json.loads(output.call_args.args[0])
            self.assertEqual(doc['operations'][0]['status'],'INCOMPLETE_UNKNOWN_DO_NOT_RETRY')
            self.assertFalse(doc['autoRetry'])

    def test_journal_result_never_overwritten(self):
        with tempfile.TemporaryDirectory() as folder:
            report=local.Journal(Path(folder),'audit',COMMIT)
            report.finish()
            with self.assertRaises(FileExistsError):report.finish()

    def test_empty_git_source_can_be_hashed_but_empty_report_is_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'empty.py';path.write_bytes(b'')
            self.assertEqual(local.read_bytes(path,allow_empty=True),b'')
            with self.assertRaises(local.Stop):local.read_bytes(path)

    def test_read_only_adapter_no_writing_interface(self):
        remote=Mock();gate=Mock();adapter=local.ReadOnlyRemote(remote,gate)
        for name in ('s','new','remove_own','parents','replace','mkdir'):
            self.assertFalse(hasattr(adapter,name))
        adapter.read('/fixture')
        remote.read.assert_called_once_with('/fixture')

    def test_write_intent_recorded_even_if_transport_loses_receipt(self):
        raw=Mock();raw.new.side_effect=OSError('unknown')
        report={};remote=local.TimedRemote(raw,Mock(),report)
        with self.assertRaises(OSError):remote.new('/fixture',b'not-a-secret')
        self.assertTrue(report['remoteWrites'])
        self.assertFalse(report['lastMutationReceipt'])
        self.assertNotIn('not-a-secret',str(report))

    def test_unknown_low_level_mutation_refused(self):
        with self.assertRaises(local.Stop):local.TimedClient(Mock(),Mock(),{}).unlink('/x')

    def test_cached_sources_are_revalidated_without_api(self):
        repair=Mock();repair.PROOF='source-proof.json';repair.MAX_BYTES=1000
        raw=b'fixed-source';scope={'captures':[{'runId':1,'size':len(raw),'digest':'sha256:'+local.digest(raw)}]}
        with tempfile.TemporaryDirectory() as folder,patch.object(local,'backend',return_value=(repair,None,None)):
            path=Path(folder);(path/'capture-1.zip').write_bytes(raw);(path/repair.PROOF).write_bytes(b'[]')
            _,sha=local.source_bundle(scope,path,AT)
            self.assertRegex(sha,local.DIGEST)
            repair.read_sources.assert_called_once_with(scope,path,AT)
            repair.request.assert_not_called()
            (path/'capture-1.zip').write_bytes(b'corrupt')
            with self.assertRaises(local.Stop):local.source_bundle(scope,path,AT)


class Publication(unittest.TestCase):
    def setUp(self):
        self.repair,self.runtime,self.locks=Mock(),Mock(),Mock()
        self.runtime.DIR='/web/_isegye_idol/.albums-feed'
        self.runtime.path.side_effect=lambda name:self.runtime.DIR+'/'+name
        self.locks.LOCK='/web/_isegye_idol/.deploy-lock'
        self.locks.RECOVERY_LOCK='/web/_isegye_idol/.deploy-recovery-lock'
        self.remote=Mock();self.remote.info.return_value=None
        self.gate=Mock();self.before,self.after=b'before',b'after'
        self.evidence={'candidateSha256':local.digest(self.after),'protected':{'router':'same'},'stats':{'conflicts':0}}
        self.approved={'checkedAt':AT.isoformat(),'evidence':self.evidence}
        self.report={'approvedLocalAuditDigest':APPROVAL,'operationId':'d'*32}
        self.fence=Mock();self.locks.acquire.return_value=self.fence
        self.repair.plan.return_value=(self.evidence,self.before,self.after)
        self.repair.observe.return_value=(self.after,{},self.evidence['protected'])
        self.repair.apply.side_effect=lambda *a,**kw:self.report.update(status='history_published_and_verified')
        self.locks.release.side_effect=lambda *a:self.report.update(productionLock={'state':'released'})
        self.enterContext(patch.object(local,'backend',return_value=(self.repair,self.runtime,self.locks)))
        self.enterContext(patch.object(local,'now',return_value=AT+timedelta(minutes=1)))

    def execute(self):
        local.local_apply(self.remote,{},'b'*64,[],COMMIT,self.approved,self.gate,self.report)

    def test_success_requires_both_locks_and_final_readback(self):
        self.execute()
        self.assertIs(self.repair.apply.call_args.kwargs['production_fence'],self.fence)
        self.locks.release.assert_called_once_with(self.remote,self.fence)
        self.assertTrue(self.report['productionFenceReleased'])
        self.assertTrue(self.report['auditConsumed'])
        self.assertEqual(self.report['status'],'history_published_and_verified')

    def test_consumed_marker_uses_audit_digest_not_process_or_actions_run(self):
        self.execute()
        path=self.remote.new.call_args.args[0]
        self.assertIn(APPROVAL[7:],path)
        self.assertNotIn(self.report['operationId'],path)
        marker=json.loads(self.remote.new.call_args.args[1])
        self.assertNotIn('runId',marker)

    def test_changed_candidate_stops_before_fence(self):
        self.approved['evidence']={}
        with self.assertRaises(local.Stop):self.execute()
        self.locks.acquire.assert_not_called();self.remote.new.assert_not_called()

    def test_existing_consumed_marker_stops_before_fence(self):
        self.remote.info.return_value=object()
        with self.assertRaises(local.Stop):self.execute()
        self.locks.acquire.assert_not_called()

    def test_lost_safety_check_before_fence_never_writes(self):
        self.gate.check.side_effect=[None,OSError('unavailable')]
        with self.assertRaises(OSError):self.execute()
        self.locks.acquire.assert_not_called()

    def test_lost_safety_check_after_fence_retains_fence(self):
        self.gate.check.side_effect=[None,None,OSError('unavailable')]
        with self.assertRaises(OSError):self.execute()
        self.repair.apply.assert_not_called();self.locks.release.assert_not_called()
        self.assertTrue(self.report['productionFenceRetainedOrUnknown'])

    def test_changed_owner_stops_before_marker(self):
        self.runtime.active.side_effect=OSError('changed')
        with self.assertRaises(OSError):self.execute()
        self.remote.new.assert_not_called();self.repair.apply.assert_not_called()
        self.locks.release.assert_not_called()

    def test_unknown_write_keeps_root_fence(self):
        self.repair.apply.side_effect=OSError('no receipt')
        with self.assertRaises(OSError):self.execute()
        self.locks.release.assert_not_called()
        self.assertTrue(self.report['remoteWrites'])

    def test_wrong_final_readback_does_not_release(self):
        self.repair.observe.return_value=(b'other',{},self.evidence['protected'])
        with self.assertRaises(local.Stop):self.execute()
        self.locks.release.assert_not_called()

    def test_release_cleanup_pending_is_not_success(self):
        self.locks.release.side_effect=lambda *a:self.report.update(productionLock={'state':'released_cleanup_pending'})
        with self.assertRaises(local.Stop):self.execute()
        self.assertEqual(self.report['status'],'failed')
        self.assertFalse(self.report['productionFenceReleased'])

    def test_keyboard_interrupt_retains_fence_and_is_not_success(self):
        self.repair.apply.side_effect=KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):self.execute()
        self.locks.release.assert_not_called()
        self.assertEqual(self.report['status'],'failed')
        self.assertTrue(self.report['productionFenceRetainedOrUnknown'])

    def test_expired_audit_before_first_remote_mutation(self):
        self.approved['checkedAt']=(AT-timedelta(days=2)).isoformat()
        with self.assertRaises(local.Stop):self.execute()
        self.locks.acquire.assert_not_called()

    def test_expiry_rechecked_before_activation(self):
        self.execute()
        guard=self.repair.apply.call_args.kwargs['check_main']
        with patch.object(local,'now',return_value=AT+timedelta(days=2)),self.assertRaises(local.Stop):guard(COMMIT)


if __name__ == '__main__':
    unittest.main()
