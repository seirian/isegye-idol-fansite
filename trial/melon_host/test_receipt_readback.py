"""Integration tests: disposable MariaDB only, synthetic evidence, no host or Melon access."""
import copy, hashlib, json, subprocess,sys,tempfile, unittest
from pathlib import Path
from receipt_readback import CHARTS,render
from shared_profile import build

SLOT=1796688000 # 2026-12-08 09:00 KST; artificial rows are not observations

def sql(q):
    return subprocess.run(['docker','exec','-i','melon-verify-local','mariadb','-uroot','--batch','--skip-column-names','seirian'],input=q,text=True,capture_output=True,check=True).stdout.splitlines()

def digest(v):return hashlib.sha256(v).hexdigest()

def rows(raw):return json.dumps(raw,separators=(',',':')).encode()

class Readback(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as tmp:
            dest=Path(tmp)/'profile';build('seirian',dest);sql((dest/'install.sql').read_text())
    def setUp(self):
        self.raw=b'<html>synthetic-only</html>';self.ranks=rows([[str(1000+i),i] for i in range(1,101)])
        h={'rows':100,'sourceSha256':digest(self.raw),'ranksSha256':digest(self.ranks)}
        self.records=[{'scope':'inour_host_trial','slot':'2026-12-08T09:00:00+09:00','startedUtc':'2026-12-08T00:01:00+00:00'},{'anonymousStatus':403}]
        for i,state in ((1,'saved'),(2,'already_saved')):
            self.records.extend([{'request':i,'phase':'sending','at':f'2026-12-08T00:0{i}:10+00:00'},{'request':i,'http':200,'charts':{k:dict(h,state=state) for k in CHARTS}}])
        self.records.append({'endpointChecksPassed':True,'databaseIndependentlyVerified':False,'recurringScheduleVerified':False,'productionPublished':False})
        self.slot=int(__import__('datetime').datetime.fromisoformat(self.records[0]['slot']).timestamp())
        # Only this test fixture may delete rows, inside the disposable CI container.
        sql('DELETE FROM isegye_melon_trial_capture; DELETE FROM isegye_melon_trial_attempt;')
        for k in CHARTS:
            sql(f"INSERT INTO isegye_melon_trial_attempt(slot_utc,chart) VALUES({self.slot},'{k}'); INSERT INTO isegye_melon_trial_capture(slot_utc,chart,source_bytes,source_sha,ranks_bytes,ranks_sha) VALUES({self.slot},'{k}',UNHEX('{self.raw.hex()}'),'{digest(self.raw)}',UNHEX('{self.ranks.hex()}'),'{digest(self.ranks)}');")
    def result(self):
        text='\n'.join(map(json.dumps,self.records));return [r.split('\t')[-1] for r in sql(render(text))]
    def test_complete(self):self.assertEqual(self.result(),['PASS','PASS'])
    def test_source_changed(self):
        sql("UPDATE isegye_melon_trial_capture SET source_bytes=0x01 WHERE chart='melon_hot100';");self.assertEqual(self.result(),['FAIL','PASS'])
    def test_no_capture(self):
        sql('DELETE FROM isegye_melon_trial_capture;');self.assertEqual(self.result(),['FAIL','FAIL'])
    def test_extra_attempt(self):
        sql(f"INSERT INTO isegye_melon_trial_attempt(slot_utc,chart) VALUES({self.slot},'unexpected');");self.assertEqual(self.result(),['FAIL','FAIL'])
    def test_bound_wrong_rank(self):
        bad=rows([['9999',1]]*100);h=digest(bad)
        sql(f"UPDATE isegye_melon_trial_capture SET ranks_bytes=UNHEX('{bad.hex()}'),ranks_sha='{h}' WHERE chart='melon_hot100';")
        for n in [3,5]: self.records[n]['charts']['melon_hot100']['ranksSha256']=h
        self.assertEqual(self.result(),['FAIL','PASS'])
    def test_mismatched_endpoint_receipts(self):
        self.records[5]['charts']['melon_top100']['ranksSha256']='a'*64
        with self.assertRaises(ValueError): self.result()
    def test_missing_endpoint_success(self):
        self.records.pop()
        with self.assertRaises(ValueError): self.result()

if __name__=='__main__':unittest.main()
