import os,json,time,secrets,hashlib,subprocess,tempfile,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];MOD=ROOT/'monitoring/MelonOneSlot.php'
class HostedSlotTest(unittest.TestCase):
 def test_capture_replay_integrity_and_denials(self):
  with tempfile.TemporaryDirectory() as td:
   wd=Path(td);dr=wd/'.melon-capture-dec08-v1';dr.mkdir(mode=0o700);slot=1796727600;now=slot+300;key=secrets.token_hex(32); grant=dr/'grant';runner=wd/'runner.php'
   runner.write_text('''<?php namespace Isegye\\Access;
function time(){return (int)getenv('NOW');}
function curl_init($u){return $u;}
function curl_setopt_array($h,$a){$GLOBALS['testWrite']=$a[CURLOPT_WRITEFUNCTION];return true;}
function curl_getinfo($h,$o){return 200;}
function curl_exec($u){$map=['https://www.melon.com/chart/index.htm'=>1,'https://www.melon.com/chart/hot100/index.htm?chartType=D100'=>2];if(!isset($map[$u]))throw new \\Exception('invalid destination');file_put_contents(__DIR__.'/fetches',$map[$u]."\\n",FILE_APPEND);$b='<html><div class="calendar_prid"><span class="year">2026.12.08</span><span class="hour">20:00</span></div><table>';for($i=1;$i<=100;$i++)$b.='<tr data-song-no="'.(1000*$map[$u]+$i).'"><td><span class="rank">'.$i.'</span></td></tr>';$b.='</table></html>';return ($GLOBALS['testWrite'])($u,$b)===strlen($b);}
require getenv('MODULE');MelonOneSlot::serve(__DIR__);fwrite(STDERR,(string)http_response_code());''')
   env=dict(os.environ,NOW=str(now),MODULE=str(MOD),HTTPS='on',REQUEST_URI='/ops/melon-trial/one-slot',REQUEST_METHOD='POST',CONTENT_LENGTH='0',HTTP_AUTHORIZATION='Bearer '+key)
   def ask(a='capture',**kw):
    e={**env,'HTTP_X_MELON_ACTION':a,**kw};q=subprocess.run(['php',str(runner)],env=e,capture_output=True,check=True);return int(q.stderr),json.loads(q.stdout) if q.stdout else None
   self.assertEqual(ask(),(404,None));grant.write_text(f'{slot} {now+300} {hashlib.sha256(key.encode()).hexdigest()}\n');grant.chmod(0o600)
   for bad in ({'HTTP_AUTHORIZATION':'Bearer '+secrets.token_hex(32)},{'REQUEST_METHOD':'GET'},{'QUERY_STRING':'oops'},{'CONTENT_LENGTH':'1'},{'NOW':str(now+400)}):self.assertEqual(ask(**bad),(404,None))
   self.assertEqual(ask()[0],503);self.assertEqual(ask('writable'),(200,{'slot':slot,'writable':True}));self.assertFalse((wd/'fetches').exists());code,first=ask();self.assertEqual(code,200);self.assertEqual((wd/'fetches').read_text(),'1\n2\n')
   def files():return {f.name:(f.stat().st_mtime_ns,f.stat().st_mode & 0o777,f.read_bytes()) for f in dr.iterdir()}
   snap=files();code,again=ask();self.assertEqual(code,200);self.assertEqual(files(),snap)
   for chart in ('top','hot'):
    self.assertEqual(first[chart]['state'],'saved');self.assertEqual(again[chart],{**first[chart],'state':'already_saved'});self.assertEqual(len(json.loads(snap[chart+'.ranks'][2])),100)
   self.assertTrue(all(v[1]==0o600 for v in snap.values()));(dr/'top.raw').write_bytes(b'corrupt');b=files();self.assertEqual(ask()[0],503);self.assertEqual(files(),b);(dr/'top.receipt').unlink();self.assertEqual(ask()[0],503);self.assertEqual((wd/'fetches').read_text(),'1\n2\n');grant.unlink();self.assertEqual(ask(),(404,None))
if __name__=='__main__':unittest.main()
