"""No network, credentials, or production connection. Local writer safety contracts."""
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
import stat
import json
import sys
import unittest
from unittest.mock import Mock,patch
import zipfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
import album_history_local as local
import album_history_repair as repair
import album_runtime as runtime
import production_lock as locks

SHA='a'*40
AT=datetime(2026,12,15,1,0,tzinfo=timezone.utc)
RID=123

def rows(completed=False):
    state='completed' if completed else 'in_progress'
    outcome='success' if completed else None
    run={'id':RID,'run_attempt':1,'head_sha':SHA,'head_branch':'main',
         'path':local.WORKFLOW,'event':'workflow_dispatch','status':state,
         'conclusion':outcome,'repository':{'full_name':local.REPO},
         'head_repository':{'full_name':local.REPO},'run_started_at':(AT-timedelta(minutes=1)).isoformat()}
    hold={'name':local.HOLD_STEP,'status':state,'conclusion':outcome,'started_at':AT.isoformat(),
          'completed_at':(AT+timedelta(seconds=900)).isoformat() if completed else None}
    job={'name':local.HOLD_JOB,'run_id':RID,'status':state,'conclusion':outcome,
         'steps':[{'name':'Validate explicit local reservation without hosting credentials','conclusion':'success'},
                  {'name':'Publish reservation evidence only','conclusion':'success'},hold]}
    jobs={'total_count':2,'jobs':[job,{'name':'repair','status':'completed','conclusion':'skipped'}]}
    return run,jobs

class Reservation(unittest.TestCase):
    def test_live_exact_reservation(self):
        reader=Mock(side_effect=rows())
        with patch.object(local,'now',return_value=AT+timedelta(seconds=30)):
            _,start,end=local.reservation_run(reader,RID,SHA)
        self.assertEqual(start,AT)
        self.assertEqual(end,AT+timedelta(seconds=900))

    def test_cancelled_or_rerun_not_authorized(self):
        for key,value in [('status','completed'),('run_attempt',2),('head_sha','b'*40),
                          ('event','push'),('path','.github/workflows/ci.yml')]:
            run,jobs=rows();run[key]=value
            with self.subTest(key=key),self.assertRaises(ValueError):
                local.reservation_run(Mock(side_effect=[run,jobs]),RID,SHA)

    def test_wrong_or_unstarted_hold_refused(self):
        run,jobs=rows();jobs['jobs'][0]['steps'][-1]['status']='queued'
        with self.assertRaises(ValueError):local.reservation_run(Mock(side_effect=[run,jobs]),RID,SHA)

    def test_non_skipped_repair_job_refused(self):
        run,jobs=rows();jobs['jobs'][1]['conclusion']='success'
        with self.assertRaises(ValueError):local.reservation_run(Mock(side_effect=[run,jobs]),RID,SHA)

    def test_early_finished_hold_refused(self):
        run,jobs=rows(True);jobs['jobs'][0]['steps'][-1]['completed_at']=(AT+timedelta(seconds=60)).isoformat()
        with self.assertRaises(ValueError):local.reservation_run(Mock(side_effect=[run,jobs]),RID,SHA,True)

    def test_expired_hold_refused(self):
        with patch.object(local,'now',return_value=AT+timedelta(seconds=901)),self.assertRaises(ValueError):
            local.reservation_run(Mock(side_effect=rows()),RID,SHA)

    def test_pause_variables_fail_closed(self):
        good={'total_count':0,'variables':[]}
        for bad in ({'total_count':1,'variables':[]},
                    {'total_count':1,'variables':[{'name':'PRODUCTION_PAUSED','value':'true'}]},
                    {'total_count':1,'variables':[{'name':'ISEGYE_ALBUMS_PAUSED','value':'true'}]}):
            with self.assertRaises(ValueError):local.check_pauses(Mock(side_effect=[good,bad]))

    def test_other_active_run_stops(self):
        permit={'runId':RID,'startedAt':AT.isoformat(),'expiresAt':(AT+timedelta(seconds=900)).isoformat()}
        gate=local.Gate(lambda:Mock(),SHA,permit,now_fn=lambda:AT+timedelta(seconds=30))
        with patch.object(local,'check_main'),patch.object(local,'check_pauses'), \
             patch.object(local,'reservation_run',return_value=({},AT,AT+timedelta(seconds=900))), \
             patch.object(local,'list_active_runs',return_value={RID:{'status':'in_progress'},456:{'status':'queued'}}):
            with self.assertRaises(ValueError):gate.check()

    def test_read_only_adapter_has_no_writer(self):
        remote=Mock()
        adapter=local.ReadOnlyRemote(remote,Mock())
        for name in ('s','new','remove_own','mkdir','replace'):
            self.assertFalse(hasattr(adapter,name))
        adapter.read('/fixture')
        remote.read.assert_called_once_with('/fixture')

    def test_report_digest_mismatch_before_any_permit_access(self):
        reader=Mock()
        with self.assertRaises(ValueError):
            local.review_local_audit(b'{}','sha256:'+'0'*64,SHA,reader,AT)
        reader.assert_not_called()

    def test_review_bound_to_completed_local_audit_and_same_main(self):
        permit={'runId':RID,'startedAt':AT.isoformat(),'expiresAt':(AT+timedelta(seconds=900)).isoformat()}
        doc={'schemaVersion':3,'transport':'operator_pc','mode':'audit','status':'audit_ready',
             'commit':SHA,'remoteWrites':False,'lockCreated':False,'accountStoreAccessed':False,
             'reservation':permit,'checkedAt':(AT+timedelta(seconds=1)).isoformat(),
             'finishedAt':(AT+timedelta(seconds=60)).isoformat(),
             'evidence':{'commit':SHA,'beforeSha256':'1'*64,'candidateSha256':'2'*64,'manifestSha256':'3'*64,
                         'stats':{'addedPoints':288,'replacedErrorPoints':0,'conflicts':0}}}
        raw=repair.encoded(doc);digest='sha256:'+repair.digest(raw)
        with patch.object(local,'read_permit',return_value=permit) as verify:
            self.assertEqual(local.review_local_audit(raw,digest,SHA,Mock(),AT+timedelta(minutes=16)),doc)
            self.assertTrue(verify.call_args.kwargs['completed'])
            with self.assertRaises(ValueError):
                local.review_local_audit(raw,digest,SHA,Mock(),AT+timedelta(days=2))

    def test_workflow_keeps_old_paths_and_has_no_sftp_secret_in_reservation(self):
        src=(ROOT/'.github/workflows/album-history-repair.yml').read_text()
        self.assertNotIn('schedule:',src)
        self.assertIn('group: isegye-inour-production',src)
        self.assertIn("inputs.mode == 'audit' || inputs.mode == 'apply'",src)
        reserve=src.split('  local-reservation:',1)[1]
        self.assertIn('sleep 900',reserve)
        self.assertIn('environment: production',reserve)
        self.assertNotIn('ISEGYE_SFTP_PASSWORD',reserve)
        self.assertNotIn('secrets.',reserve)

class LocalApply(unittest.TestCase):
    def setUp(self):
        self.remote=Mock()
        self.remote.info.return_value=None
        self.gate=Mock();self.gate.permit={'runId':456}
        self.before,self.after=b'before',b'after'
        self.ev={'candidateSha256':repair.digest(self.after),'protected':{'router':'same'},'stats':{'conflicts':0}}
        self.approved={'checkedAt':AT.isoformat(),'evidence':self.ev}
        self.report={'approvedLocalAuditDigest':'sha256:'+'1'*64}
        self.fence=Mock()
        self.enterContext(patch.object(local,'now',return_value=AT+timedelta(minutes=1)))
        self.plan=self.enterContext(patch.object(repair,'plan',return_value=(self.ev,self.before,self.after)))
        self.acquire=self.enterContext(patch.object(locks,'acquire',return_value=self.fence))
        self.active=self.enterContext(patch.object(runtime,'active'))
        self.release=self.enterContext(patch.object(locks,'release',side_effect=lambda r,f:self.report.update(productionLock={'state':'released'})))
        self.private=self.enterContext(patch.object(repair,'private_bytes'))
        self.observe=self.enterContext(patch.object(repair,'observe',return_value=(self.after,{},self.ev['protected'])))
        def applied(*args,**kwargs):
            self.report.update(status='history_published_and_verified',remoteWrites=True,lockReleased=True)
        self.apply=self.enterContext(patch.object(repair,'apply',side_effect=applied))

    def execute(self):
        local.local_apply(self.remote,{},'b'*64,[],SHA,self.approved,self.gate,self.report)

    def test_reuses_existing_transaction_and_releases_fence_after_readback(self):
        self.execute()
        self.assertIs(self.apply.call_args.kwargs['production_fence'],self.fence)
        self.assertIs(self.observe.call_args.kwargs['production_fence'],self.fence)
        self.release.assert_called_once_with(self.remote,self.fence)
        self.assertTrue(self.report['productionFenceReleased'])
        self.assertTrue(self.report['reservationConsumed'])

    def test_reject_changed_live_base_before_remote_writes(self):
        self.approved['evidence']={}
        with self.assertRaises(ValueError):self.execute()
        self.acquire.assert_not_called()
        self.remote.new.assert_not_called()

    def test_consumed_reservation_refused_before_fence(self):
        self.remote.info.return_value=object()
        with self.assertRaises(ValueError):self.execute()
        self.acquire.assert_not_called()

    def test_lost_reservation_preserves_fence(self):
        self.gate.check.side_effect=[None,None,ValueError('lost')]
        with self.assertRaises(ValueError):self.execute()
        self.apply.assert_not_called()
        self.release.assert_not_called()
        self.assertTrue(self.report['productionFenceRetainedOrUnknown'])

    def test_lost_reservation_before_fence_never_writes(self):
        self.gate.check.side_effect=[None,ValueError('lost before fence')]
        with self.assertRaises(ValueError):self.execute()
        self.acquire.assert_not_called()
        self.remote.new.assert_not_called()

    def test_lost_fence_before_marker_never_calls_album_transaction(self):
        self.active.side_effect=ValueError('owner changed')
        with self.assertRaises(ValueError):self.execute()
        self.remote.new.assert_not_called()
        self.apply.assert_not_called()
        self.release.assert_not_called()

    def test_uncertain_album_transaction_never_releases_fence(self):
        self.apply.side_effect=IOError('uncertain')
        with self.assertRaises(IOError):self.execute()
        self.release.assert_not_called()
        self.assertTrue(self.report['productionFenceRetainedOrUnknown'])

    def test_final_readback_mismatch_retains_fence(self):
        self.observe.return_value=(b'other',{},self.ev['protected'])
        with self.assertRaises(ValueError):self.execute()
        self.release.assert_not_called()
        self.assertTrue(self.report['productionFenceRetainedOrUnknown'])


class RuntimeFence(unittest.TestCase):
    def setUp(self):
        self.remote=Mock()
        self.remote.info.side_effect=lambda p: None if p==locks.RECOVERY_LOCK else SimpleNamespace(st_mode=stat.S_IFDIR|0o700 if p==locks.LOCK else stat.S_IFREG|0o600)
        self.owner={'ref':'local','repository':locks.REPO,'runId':None,'runAttempt':None,
                    'workflowRef':'local','commit':SHA,'purpose':'local_album_history_repair'}
        self.fence=locks.HeldLock(locks.LOCK,self.owner,locks.encoded(self.owner))
        import inour_sftp as d
        def read(path):
            if path==d.ROOT+'/.isegye-owner':return d.OWNER
            if path==locks.LOCK+'/'+locks.OWNER_NAME:return self.fence.raw
            if path==d.ROOT+'/.htaccess':return b'router'
            return b'{"dailyAlbums":{"schemaVersion":1,"catalogTrackIds":["x"]}}'
        self.remote.read.side_effect=read
        self.enterContext(patch.object(runtime.routing,'release_of',return_value=('rfixture',True)))
        self.enterContext(patch('album_releases.load_catalog',return_value={'songs':[{'id':'x'}]}))

    def test_normal_actions_path_still_refuses_production_lock(self):
        with self.assertRaises(runtime.d.Stop):runtime.active(self.remote)

    def test_exact_owned_local_fence_allows_only_scoped_active_check(self):
        self.assertEqual(runtime.active(self.remote,production_fence=self.fence)[1],'rfixture')

    def test_foreign_changed_or_released_fence_refused(self):
        self.fence.released=True
        with self.assertRaises(runtime.d.Stop):runtime.active(self.remote,production_fence=self.fence)
        self.fence.released=False
        self.fence.owner['purpose']='other'
        with self.assertRaises(runtime.d.Stop):runtime.active(self.remote,production_fence=self.fence)

    def test_bad_marker_mode_refused(self):
        original=self.remote.info.side_effect
        self.remote.info.side_effect=lambda p: SimpleNamespace(st_mode=stat.S_IFREG|0o644) if p==locks.LOCK+'/'+locks.OWNER_NAME else original(p)
        with self.assertRaises(runtime.d.Stop):runtime.active(self.remote,production_fence=self.fence)

if __name__ == '__main__':
    unittest.main()
