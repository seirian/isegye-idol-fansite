import os,json,time,secrets,hashlib,subprocess,tempfile,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];MOD=ROOT/'monitoring/Melon72h.php'
class HostedSlotTest(unittest.TestCase):
 def test_capture_replay_integrity_and_denials(self):self.exercise(False)
 def test_night_top_only(self):self.exercise(True)
 def exercise(self,night):
  with tempfile.TemporaryDirectory() as td:
   wd=Path(td);slot=1797206400+(16*3600 if night else 0);now=slot+720;parent=wd/'.melon-capture-72h-dec14-v1';parent.mkdir(mode=0o700);dr=parent/str(slot);dr.mkdir(mode=0o700);key=secrets.token_hex(32); grant=dr/'grant';runner=wd/'runner.php'
   for p,raw in ((parent/'.owner','melon-72h-dec14-v1\n'),(parent/'.htaccess','Require all denied\n'),(dr/'.htaccess','Require all denied\n')):p.write_text(raw);p.chmod(0o600)
   expected=('top',) if night else ('top','hot');expected_fetches='1\n' if night else '1\n2\n'
   runner.write_text('''<?php namespace Isegye\\Access;
function time(){return (int)getenv('NOW');}
function curl_init($u){return $u;}
function curl_setopt_array($h,$a){$GLOBALS['testWrite']=$a[CURLOPT_WRITEFUNCTION];return true;}
function curl_getinfo($h,$o){return 200;}
function curl_exec($u){$map=['https://www.melon.com/chart/index.htm'=>1,'https://www.melon.com/chart/hot100/index.htm?chartType=D100'=>2];if(!isset($map[$u]))throw new \\Exception('invalid destination');file_put_contents(__DIR__.'/fetches',$map[$u]."\\n",FILE_APPEND);$b='<html><div class="calendar_prid"><span class="year">'.gmdate('Y.m.d',(int)getenv('SLOT')+32400).'</span><span class="hour">'.gmdate('H:i',(int)getenv('SLOT')+32400).'</span></div><table>';for($i=1;$i<=100;$i++)$b.='<tr data-song-no="'.(1000*$map[$u]+$i).'"><td><span class="rank">'.$i.'</span></td></tr>';$b.='</table></html>';return ($GLOBALS['testWrite'])($u,$b)===strlen($b);}
require getenv('MODULE');Melon72h::serve(__DIR__);fwrite(STDERR,(string)http_response_code());''')
   env=dict(os.environ,NOW=str(now),SLOT=str(slot),MODULE=str(MOD),HTTPS='on',REQUEST_URI='/ops/melon-trial/72h',REQUEST_METHOD='POST',CONTENT_LENGTH='0',HTTP_AUTHORIZATION='Bearer '+key)
   def ask(a='capture',**kw):
    e={**env,'HTTP_X_MELON_ACTION':a,**kw};q=subprocess.run(['php',str(runner)],env=e,capture_output=True,check=True);return int(q.stderr),json.loads(q.stdout) if q.stdout else None
   self.assertEqual(ask(),(404,None));grant.write_text(f'{slot} {now+300} {hashlib.sha256(key.encode()).hexdigest()}\n');grant.chmod(0o600)
   for bad in ({'HTTP_AUTHORIZATION':'Bearer '+secrets.token_hex(32)},{'REQUEST_METHOD':'GET'},{'QUERY_STRING':'oops'},{'CONTENT_LENGTH':'1'},{'NOW':str(now+400)}):self.assertEqual(ask(**bad),(404,None))
   self.assertEqual(ask(NOW=str(slot+719)),(404,None));self.assertEqual(ask(NOW=str(slot+3600)),(404,None));self.assertEqual(ask()[0],503);self.assertEqual(ask('writable'),(200,{'slot':slot,'writable':True}));self.assertFalse((wd/'fetches').exists());code,first=ask();self.assertEqual(code,200);self.assertEqual((wd/'fetches').read_text(),expected_fetches)
   def files():return {f.name:(f.stat().st_mtime_ns,f.stat().st_mode & 0o777,f.read_bytes()) for f in dr.iterdir()}
   snap=files();code,again=ask();self.assertEqual(code,200);self.assertEqual(files(),snap)
   self.assertEqual(set(first),{'slot',*expected})
   self.assertEqual(set(again),{'slot',*expected})
   if night:self.assertFalse(any(p.name.startswith('hot.') for p in dr.iterdir()))
   for chart in expected:
    self.assertEqual(first[chart]['state'],'saved');self.assertEqual(again[chart],{**first[chart],'state':'already_saved'});self.assertEqual(len(json.loads(snap[chart+'.ranks'][2])),100)
   self.assertTrue(all(v[1]==0o600 for v in snap.values()));(dr/'top.raw').write_bytes(b'corrupt');b=files();self.assertEqual(ask()[0],503);self.assertEqual(files(),b);(dr/'top.receipt').unlink();self.assertEqual(ask()[0],503);self.assertEqual((wd/'fetches').read_text(),expected_fetches);grant.unlink();self.assertEqual(ask(),(404,None))

class PlanTest(unittest.TestCase):
 def test_fixed_denominator_and_delivery(self):
  import sys
  sys.path.insert(0,str(ROOT/'scripts'))
  from melon_72h_plan import START,END,expected,target,charts
  rows=expected()
  self.assertEqual(END-START,72*3600)
  self.assertEqual((START,END),(1797206400,1797465600))
  self.assertIn(f'const START={START};',MOD.read_text())
  self.assertIn(f'const END={END};',MOD.read_text())
  self.assertIn("cron: '12 * 14-16 12 *'",(ROOT/'.github/workflows/melon-private-72h.yml').read_text())
  self.assertIn("MARKER='[melon-72h-20261214] '",(ROOT/'scripts/melon_72h_plan.py').read_text())
  self.assertEqual(len(rows),72)
  self.assertEqual(sum('top' in r['charts'] for r in rows),72)
  self.assertEqual(sum('hot' in r['charts'] for r in rows),54)
  self.assertEqual(sum(r['hotNotPublished'] for r in rows),18)
  self.assertEqual(target(START+720,START+1000),START)
  for created,now in ((START-3600+720,START-3600+720),(START+719,START+720),(START+720,START+3600+720),(END+720,END+720)):
   with self.assertRaises(ValueError):target(created,now)
  self.assertEqual(charts(START+16*3600),('top',))
  self.assertEqual(charts(START+22*3600),('top','hot'))
 def test_gateway_preserves_historical_bytes(self):
  import sys
  sys.path.insert(0,str(ROOT/'scripts'))
  from build_batch_monitor_host import patched,ONE_SLOT_HOOK,TRIAL72_HOOK
  gw=patched((ROOT/'auth/Gateway.php').read_text())
  self.assertEqual(ONE_SLOT_HOOK,"        if ($path === '/ops/melon-trial/one-slot') {\n            require_once $this->runtime.'/MelonOneSlot.php';\n            MelonOneSlot::serve($this->root); return;\n        }\n")
  old=(ROOT/'monitoring/MelonOneSlot.php').read_bytes()
  self.assertEqual(hashlib.sha1(f'blob {len(old)}\0'.encode()+old).hexdigest(),'faf6ebd33cabcfaedbfed5826e4c4cb75d0545b2')
  self.assertEqual(gw.count(ONE_SLOT_HOOK),1)
  self.assertEqual(gw.count(TRIAL72_HOOK),1)
  self.assertEqual(hashlib.sha256(gw.replace(ONE_SLOT_HOOK+TRIAL72_HOOK,'',1).encode()).hexdigest(),'e49a2be5e8fcb2b66474a01598c0fac38af1ddd8d171bcc287e7b74e58241677')
if __name__=='__main__':unittest.main()
