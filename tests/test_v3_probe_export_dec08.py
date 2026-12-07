import copy
import hashlib
import unittest
from unittest.mock import patch
from batch_v3.config import canonical
from batch_v3.export_observation import export_observation, URLS

T='2026-12-07T15:00:00+00:00'; C='2026-12-07T15:02:00+00:00'; K='melon_top100'
class Memory:
    def __init__(self):self.blobs={}
    def put(self,kind,b):
        h=hashlib.sha256(b).hexdigest();path=f'trial-preflight/melon/{K}/20261207T150000Z/{kind}-{h}.bin';self.blobs[path]=b;return dict(kind=kind,path=path,sha256=h,bytes=len(b),indexed_at=T)
    def read(self,r):return self.blobs[r['path']]

class ProbeExport(unittest.TestCase):
    def setUp(self):
        self.a=Memory();raw=self.a.put('raw',b'private body - do not export');self.doc={'checkedAt':C,'charts':{K:{'source':URLS[K],'sourceAt':T,'responseSha256':raw['sha256'],'rows':[[str(i),i] for i in range(1,101)]}}};ref=self.a.put('validated',canonical(self.doc));self.r={'trialStarted':False,'productionChanged':False,'status':'incomplete','sourceSlot':T,'checkedAt':C,'charts':{K:dict(ok=True,verified=True,reference=ref,sha256=ref['sha256'],evidence=dict(independent_source=True,source_kind=K,raw=raw)),'melon_hot100':{'ok':False}}}
    def run_export(self,r):return export_observation(r,self.a,'seirian/isegye-idol-fansite','7','1','a'*40)
    def test_partial_rank_only(self):
        with patch('batch_v3.export_observation.validate_chart',return_value=self.doc):d=self.run_export(self.r)
        self.assertEqual(d['status'],'incomplete');self.assertEqual(len(d['charts'][K]['rows']),100);self.assertFalse(d['publicationVerified']);self.assertNotIn('private body',str(d));self.assertNotIn('trial-preflight/',str(d))
    def test_wrong_scope_or_forged_complete(self):
        for key in ['scope','complete']:
            r=copy.deepcopy(self.r)
            if key=='scope':r['charts'][K]['reference']['path']='elsewhere'
            else:r['status']='complete'
            with self.subTest(key=key),patch('batch_v3.export_observation.validate_chart',return_value=self.doc),self.assertRaises(ValueError):self.run_export(r)
    def test_difference_from_reparsed_bytes(self):
        with patch('batch_v3.export_observation.validate_chart',return_value={}),self.assertRaises(ValueError):self.run_export(self.r)
    def test_pause_not_a_success(self):
        d=self.run_export(dict(trialStarted=False,status='scheduled_night_pause'));self.assertFalse(d['charts']);self.assertEqual(d['status'],'scheduled_night_pause')
