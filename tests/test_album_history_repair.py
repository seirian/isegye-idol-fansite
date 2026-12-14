"""History-only candidate and approval boundaries; never connect to production."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
import stat
import json
import sys
import unittest
from unittest.mock import Mock, patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'scripts'))
import album_history_repair as repair
import album_runtime as runtime

AT = datetime(2026,12,14,10,0,tzinfo=timezone.utc)
STAMP = '2026-12-14T01:00:00+00:00'
SHA = 'a'*40


def fixture():
    scope = {'maxPoints': 2, 'trackBindings': {'x': ['123','45']},
             'captures': [{'runId': 99, 'runAttempt': 1, 'sourceAt': STAMP}]}
    charts = {k: {'source': repair.SOURCES[k], 'sourceAt': STAMP,
                  'rows': [['123',1]]+[[str(1000+i),i] for i in range(2,101)]}
              for k in repair.KINDS}
    captured = [{'runId':99,'runAttempt':1,'status':'complete','charts':charts}]
    data = {'feed':'daily-albums','generatedAt':'2026-12-08T12:00:00+00:00',
            'publication':{'publishedAt':'2026-12-08T12:10:00+00:00'},
            'providers': {'melon': {'state':'ok'}}, 'domesticCharts': {'clock':'unchanged'},
            'tracks': {'x': {'melon': {'trackId':'123','albumId':'45','state':'ok',
                        'checkedAt':'2026-12-08T12:00:00+00:00'},
                        'charts':{k:[] for k in repair.KINDS}}}}
    return data, scope, captured


class HistoryCandidate(unittest.TestCase):
    def test_finite_real_manifest_has_six_hours_and_288_targets(self):
        scope, sha = repair.manifest()
        self.assertEqual(len(scope['trackBindings']), 24)
        self.assertEqual(len(scope['captures']), 6)
        self.assertEqual(scope['maxPoints'], 288)
        self.assertEqual(len(sha),64)

    def test_only_history_changes_and_idempotence(self):
        data, scope, captures = fixture()
        old = deepcopy(data)
        candidate, stats = repair.make_candidate(data,scope,captures)
        self.assertEqual(data,old)
        self.assertEqual(stats['addedPoints'],2)
        self.assertEqual(candidate['generatedAt'],old['generatedAt'])
        self.assertEqual(candidate['publication'],old['publication'])
        self.assertEqual(candidate['domesticCharts'],old['domesticCharts'])
        self.assertEqual(candidate['providers'],old['providers'])
        for kind in repair.KINDS:
            self.assertEqual(candidate['tracks']['x']['charts'][kind][0]['at'],STAMP)
            self.assertEqual(candidate['tracks']['x']['charts'][kind],
                             candidate['tracks']['x']['melon'][kind.removeprefix('melon_')+'History'])
        same, report = repair.make_candidate(candidate,scope,captures)
        self.assertEqual(same,candidate)
        self.assertEqual(report['alreadyPresent'],2)
        self.assertEqual(report['addedPoints'],0)

    def test_absent_track_in_complete_chart_is_real_out(self):
        data,scope,captures=fixture()
        kind=repair.KINDS[0]
        captures[0]['charts'][kind]['rows'][0]=['9999',1]
        candidate,stats=repair.make_candidate(data,scope,captures)
        self.assertEqual(candidate['tracks']['x']['charts'][kind][0]['status'],'out')
        self.assertIsNone(candidate['tracks']['x']['charts'][kind][0]['rank'])
        self.assertEqual(stats['outPoints'],1)

    def test_unapproved_night_hour_refused(self):
        data,scope,captures=fixture()
        scope['captures'][0]['sourceAt']='2026-12-13T18:00:00+00:00'
        for kind in repair.KINDS:
            captures[0]['charts'][kind]['sourceAt']=scope['captures'][0]['sourceAt']
        with self.assertRaises(ValueError): repair.make_candidate(data,scope,captures)

    def test_existing_valid_rank_wins_and_conflict_reported(self):
        data,scope,captures=fixture()
        kind=repair.KINDS[0]
        row={'at':STAMP,'trackId':'123','rank':9,'status':'ranked'}
        data['tracks']['x']['charts'][kind]=[row]
        data['tracks']['x']['melon'][kind.removeprefix('melon_')+'History']=[deepcopy(row)]
        after,stats=repair.make_candidate(data,scope,captures)
        self.assertEqual(after['tracks']['x']['charts'][kind],[row])
        self.assertEqual(stats['conflicts'],1)

    def test_only_explicit_error_can_be_replaced(self):
        data,scope,captures=fixture()
        kind=repair.KINDS[0]
        row={'at':STAMP,'trackId':'123','rank':None,'status':'error'}
        data['tracks']['x']['charts'][kind]=[row]
        data['tracks']['x']['melon'][kind.removeprefix('melon_')+'History']=[deepcopy(row)]
        after,stats=repair.make_candidate(data,scope,captures)
        self.assertEqual(stats['replacedErrorPoints'],1)
        self.assertEqual(after['tracks']['x']['charts'][kind][0]['rank'],1)

    def test_live_identity_mismatch_and_incomplete_source_refused(self):
        data,scope,captures=fixture()
        data['tracks']['x']['melon']['albumId']='other'
        with self.assertRaises(ValueError): repair.make_candidate(data,scope,captures)
        data,scope,captures=fixture()
        captures[0]['charts'][repair.KINDS[0]]['rows'].pop()
        with self.assertRaises(ValueError): repair.make_candidate(data,scope,captures)

    def test_ambiguous_history_and_alias_mismatch_fail_closed(self):
        data,scope,captures=fixture()
        kind=repair.KINDS[0]
        row={'at':STAMP,'trackId':'123','rank':1,'status':'ranked'}
        data['tracks']['x']['charts'][kind]=[row]
        with self.assertRaises(ValueError): repair.make_candidate(data,scope,captures)
        data['tracks']['x']['charts'][kind]=[row,deepcopy(row)]
        data['tracks']['x']['melon'][kind.removeprefix('melon_')+'History']=[row,deepcopy(row)]
        with self.assertRaises(ValueError): repair.make_candidate(data,scope,captures)

    def test_capacity_never_evicts_previous_points(self):
        data,scope,captures=fixture()
        kind=repair.KINDS[0]
        rows=[{'at':(AT-timedelta(days=2,minutes=i)).isoformat(),'trackId':'123',
               'rank':None,'status':'out'} for i in range(1440)]
        data['tracks']['x']['charts'][kind]=rows
        data['tracks']['x']['melon'][kind.removeprefix('melon_')+'History']=deepcopy(rows)
        with self.assertRaises(ValueError): repair.make_candidate(data,scope,captures)

    def test_audit_zip_binding_and_expiry(self):
        before,after=b'old',b'new'
        report={'schemaVersion':2,'mode':'audit','status':'audit_ready','runId':99,'runAttempt':1,
                'commit':SHA,'remoteWrites':False,'accountStoreAccessed':False,'lockCreated':False,
                'checkedAt':AT.isoformat(),'evidence':{'commit':SHA,
                'beforeSha256':repair.digest(before),'candidateSha256':repair.digest(after),
                'manifestSha256':'b'*64,'stats':{'conflicts':0,'addedPoints':2,'replacedErrorPoints':0}}}
        buffer=BytesIO()
        with zipfile.ZipFile(buffer,'w') as z:
            z.writestr(repair.REPORT,json.dumps(report))
        raw=buffer.getvalue();sha='sha256:'+repair.digest(raw)
        self.assertEqual(repair.read_audit_zip(raw,sha,SHA,99,AT),report)
        for args in [('sha256:'+'0'*64,SHA,99,AT),(sha,'b'*40,99,AT),
                     (sha,SHA,100,AT),(sha,SHA,99,AT+timedelta(days=2))]:
            with self.assertRaises(ValueError):repair.read_audit_zip(raw,*args)

    def test_workflow_has_no_schedule_and_explicit_audit_inputs(self):
        w=(ROOT/'.github/workflows/album-history-repair.yml').read_text()
        self.assertNotIn('schedule:',w)
        self.assertIn('workflow_dispatch:',w)
        self.assertIn('default: audit',w)
        self.assertIn('group: isegye-inour-production',w)
        self.assertIn('github.run_attempt == 1',w)
        self.assertIn('environment: production',w)
        self.assertNotIn('ISEGYE_SFTP_PASSWORD',w.split('name: Audit existing feed')[0])
        self.assertIn('path: album-history-repair-report.json',w)
        self.assertNotIn('album-history-repair-before.json',w)
        self.assertNotIn('album-history-repair-after.json',w)

    def test_audit_archive_refuses_raw_feed_members(self):
        buf=BytesIO()
        with zipfile.ZipFile(buf,'w') as z:
            z.writestr(repair.REPORT,'{}')
            z.writestr('raw-feed.json','{}')
        raw=buf.getvalue()
        with self.assertRaises(ValueError):
            repair.read_audit_zip(raw,'sha256:'+repair.digest(raw),SHA,99,AT)

    def test_exact_artifact_rejects_incomplete_inventory_and_wrong_bytes(self):
        raw=b'fixture'
        sha='sha256:'+repair.digest(raw)
        item={'id':77,'name':'expected','expired':False,'digest':sha,
              'size_in_bytes':len(raw),'workflow_run':{'id':99,'head_sha':SHA,'head_branch':'main'}}
        for count,returned in ((2,raw),(1,b'corrupt')):
            getter=Mock(side_effect=[{'artifacts':[item],'total_count':count},returned])
            with self.assertRaises(ValueError):
                repair.exact_artifact(getter,99,'expected',77,SHA,sha)
        getter=Mock(side_effect=[{'artifacts':[item],'total_count':1},raw])
        self.assertEqual(repair.exact_artifact(getter,99,'expected',77,SHA,sha),raw)

    def test_main_check_rejects_moved_ref_without_credentials(self):
        with patch.object(repair,'request',return_value={'object':{'sha':'b'*40}}) as reader:
            with self.assertRaises(ValueError):repair.assert_current_main(SHA)
        self.assertEqual(reader.call_args.args,(repair.API+'/git/ref/heads/main',))
        self.assertNotIn('token',reader.call_args.kwargs)


class RepairTransaction(unittest.TestCase):
    def setUp(self):
        self.data,self.scope,self.captures=fixture()
        self.before=b'original-feed'
        self.after=b'reviewed-history'
        self.protected={'previous':None,'router':repair.digest(b'router'),'release':'rfixture'}
        self.evidence={'commit':SHA,'beforeSha256':repair.digest(self.before),
                       'candidateSha256':repair.digest(self.after),'protected':self.protected,
                       'stats':{'conflicts':0,'addedPoints':2,'replacedErrorPoints':0}}
        self.approved={'mode':'audit','status':'audit_ready','remoteWrites':False,'evidence':self.evidence}
        self.remote=Mock()
        self.lock=runtime.path('.lock');self.current=runtime.path('current.json')
        self.files={self.current:self.before}
        self.remote.info.side_effect=lambda p: SimpleNamespace(st_mode=stat.S_IFREG|0o600) if p in self.files else None
        self.remote.read.side_effect=lambda p:self.files.get(p)
        self.remote.new.side_effect=lambda p,v:self.files.__setitem__(p,v)
        self.remote.remove_own.side_effect=lambda p,v:self.files.pop(p) if self.files[p]==v else None
        def replace(p,v,expected):
            if self.files[p]!=expected:raise ValueError('CAS mismatch')
            self.files[p]=v
        self.remote.replace.side_effect=replace
        def guarded_replace(remote,data,expected,report,*,before_rename=None):
            if before_rename is not None:
                before_rename()
            remote.replace(self.current,data,expected)
        self.enterContext(patch.object(repair,'replace_private',side_effect=guarded_replace))
        self.enterContext(patch.object(runtime,'active',return_value=(b'router','rfixture','unused')))
        self.check_main=Mock()
        self.enterContext(patch.object(repair,'allowed',return_value=True))
        self.enterContext(patch.object(repair,'plan',return_value=(self.evidence,self.before,self.after)))
        self.observer=self.enterContext(patch.object(repair,'observe',
            side_effect=lambda remote,own_lock=None:(self.files[self.current],self.data,self.protected)))

    def run_apply(self, approval=None, result=None):
        return repair.apply(self.remote,self.scope,'b'*64,self.captures,SHA,
                            self.approved if approval is None else approval,
                            {} if result is None else result, check_main=self.check_main)

    def test_no_write_without_exact_approval(self):
        with self.assertRaises(ValueError):self.run_apply({'mode':'audit','status':'audit_ready',
              'remoteWrites':False,'evidence':{**self.evidence,'beforeSha256':'wrong'}})
        self.remote.new.assert_not_called()
        self.remote.replace.assert_not_called()

    def test_exact_cas_readback_and_lock_return(self):
        result=self.run_apply()
        self.assertEqual(result['status'],'history_published_and_verified')
        self.assertTrue(result['verifiedReadback'])
        self.assertTrue(result['protectedFilesUnchanged'])
        self.assertTrue(result['lockReleased'])
        self.assertTrue(result['backupVerified'])
        self.assertEqual(self.files[runtime.DIR+'/'+result['backupName']],self.before)
        self.assertEqual(self.files[self.current],self.after)
        self.assertNotIn(self.lock,self.files)
        self.assertEqual(self.remote.replace.call_count,1)

    def test_changed_main_before_publish_refuses_write(self):
        self.check_main.side_effect=[None,ValueError('main moved')]
        result={}
        with self.assertRaises(ValueError):self.run_apply(result=result)
        self.assertTrue(result['backupVerified'])
        self.assertTrue(result['lockReleased'])
        self.remote.replace.assert_not_called()
        self.assertEqual(self.files[self.current],self.before)

    def test_router_change_at_activation_refuses_current_write(self):
        with patch.object(runtime,'active',return_value=(b'changed','rfixture','unused')):
            with self.assertRaises(ValueError):self.run_apply()
        self.remote.replace.assert_not_called()
        self.assertEqual(self.files[self.current],self.before)

    def test_unverified_backup_blocks_publication_and_retains_lock(self):
        result={}
        with patch.object(repair,'private_bytes',side_effect=ValueError('backup mismatch')):
            with self.assertRaises(ValueError):self.run_apply(result=result)
        self.assertTrue(result['backupAttempted'])
        self.assertFalse(result['backupVerified'])
        self.assertTrue(result['lockRetainedOrUnknown'])
        self.remote.replace.assert_not_called()
        self.assertIn(self.lock,self.files)

    def test_foreign_lock_never_removed(self):
        self.files[self.lock]=b'foreign'
        with self.assertRaises(ValueError):self.run_apply()
        self.remote.new.assert_not_called()
        self.remote.remove_own.assert_not_called()
        self.assertEqual(self.files[self.lock],b'foreign')

    def test_changed_after_acquisition_never_publishes(self):
        with patch.object(repair,'plan',side_effect=[
            (self.evidence,self.before,self.after),
            ({**self.evidence,'beforeSha256':'changed'},self.before,self.after)]):
            with self.assertRaises(ValueError):self.run_apply()
        self.remote.replace.assert_not_called()
        self.assertEqual(self.files[self.current],self.before)
        self.assertNotIn(self.lock,self.files)

    def test_protected_change_after_write_retains_lock_without_unsafe_rollback(self):
        changed={'previous':'changed','router':'same'}
        self.observer.side_effect=lambda remote,own_lock=None:(self.files[self.current],self.data,changed)
        result={}
        with self.assertRaises(ValueError): self.run_apply(result=result)
        self.assertFalse(result['verifiedReadback'])
        self.assertTrue(result['lockRetainedOrUnknown'])
        self.assertFalse(result['lockReleased'])
        self.assertEqual(self.remote.replace.call_count,1)
        self.assertIn(self.lock,self.files)

    def test_unverified_lock_return_is_not_success(self):
        self.remote.remove_own.side_effect=IOError('uncertain release')
        result={}
        with self.assertRaises(ValueError): self.run_apply(result=result)
        self.assertTrue(result['verifiedReadback'])
        self.assertFalse(result['lockReleased'])
        self.assertTrue(result['lockRetainedOrUnknown'])
        self.assertNotEqual(result.get('status'),'history_published_and_verified')

    def test_failed_replace_with_unknown_state_retains_owned_lock(self):
        def bad(p,v,expected):
            self.files[p]=b'unknown'
            raise IOError('uncertain')
        self.remote.replace.side_effect=bad
        result={}
        with self.assertRaises(IOError):self.run_apply(result=result)
        self.assertTrue(result['lockRetainedOrUnknown'])
        self.assertFalse(result['lockReleased'])
        self.assertIn(self.lock,self.files)
        self.assertEqual(self.remote.replace.call_count,1)

    def test_failed_replace_with_exact_candidate_rolls_back(self):
        calls=[]
        def failed_readback(p,v,expected):
            self.assertEqual(self.files[p],expected)
            self.files[p]=v
            calls.append(v)
            if len(calls)==1:raise IOError('readback failed')
        self.remote.replace.side_effect=failed_readback
        result={}
        with self.assertRaises(IOError):self.run_apply(result=result)
        self.assertEqual(calls,[self.after,self.before])
        self.assertTrue(result['rollbackVerified'])
        self.assertTrue(result['lockReleased'])
        self.assertEqual(self.files[self.current],self.before)


class PrivateStaging(unittest.TestCase):
    def setUp(self):
        self.remote=Mock()
        self.current=runtime.path('current.json')
        self.files={self.current:b'before'}
        self.modes={self.current:0o600}
        self.remote.read.side_effect=lambda p:self.files.get(p)
        self.remote.info.side_effect=lambda p: SimpleNamespace(st_mode=stat.S_IFREG|self.modes[p]) if p in self.files else None
        def create(p,v):
            if p in self.files:raise ValueError('existing')
            self.files[p]=v
            self.modes[p]=0o644
        self.remote.new.side_effect=create
        self.remote.s.chmod.side_effect=lambda p,m:self.modes.__setitem__(p,m)
        def rename(src,dst):
            self.assertEqual(self.modes[src],0o600)
            self.files[dst]=self.files.pop(src)
            self.modes[dst]=self.modes.pop(src)
        self.remote.s.posix_rename.side_effect=rename

    def test_private_mode_precedes_atomic_activation(self):
        result={}
        repair.replace_private(self.remote,b'after',b'before',result)
        self.assertEqual(self.files[self.current],b'after')
        self.assertEqual(self.modes[self.current],0o600)
        self.assertFalse(result['stagingOutstanding'])

    def test_activation_guard_failure_leaves_private_stage_unpublished(self):
        result={}
        guard=Mock(side_effect=ValueError('lock changed'))
        with self.assertRaises(ValueError):
            repair.replace_private(self.remote,b'after',b'before',result,before_rename=guard)
        self.remote.s.posix_rename.assert_not_called()
        self.assertEqual(self.files[self.current],b'before')
        self.assertTrue(result['stagingOutstanding'])
        staged=[p for p in self.files if p!=self.current]
        self.assertEqual(len(staged),1)
        self.assertEqual(self.modes[staged[0]],0o600)

    def test_bad_staging_permissions_never_rename(self):
        self.remote.s.chmod.side_effect=lambda p,m:None
        result={}
        with self.assertRaises(ValueError):
            repair.replace_private(self.remote,b'after',b'before',result)
        self.remote.s.posix_rename.assert_not_called()
        self.assertEqual(self.files[self.current],b'before')
        self.assertTrue(result['stagingOutstanding'])

    def test_existing_backup_not_overwritten(self):
        before=b'before'
        name=runtime.DIR+'/.history-repair-49258105181-before-'+repair.digest(before)+'.json'
        self.files[name]=b'other'
        self.modes[name]=0o600
        result={}
        with self.assertRaises(ValueError):repair.store_backup(self.remote,before,result)
        self.remote.new.assert_not_called()
        self.assertEqual(self.files[name],b'other')
        self.assertFalse(result['backupVerified'])



if __name__=='__main__':
    unittest.main()
