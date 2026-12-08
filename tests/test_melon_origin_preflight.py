import hashlib, json, os, secrets, shutil, subprocess, sys, tempfile, time, unittest
from pathlib import Path
from types import SimpleNamespace
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
import check_melon_web_origin as p

class Remote:
    def __init__(self): self.value=None; self.mode=0; self.s=self; self.writes=0
    def info(self,name): assert name==p.GRANT; return None if self.value is None else SimpleNamespace(st_mode=self.mode)
    def read(self,name): assert name==p.GRANT; return self.value
    def new(self,name,data): assert self.info(name) is None; self.value=data; self.writes+=1
    def chmod(self,name,mode): assert name==p.GRANT; self.mode=mode
    def remove_own(self,name,value): assert self.read(name)==value; self.value=None
    def send(self,key=None):
        if self.value and key and hashlib.sha256(key.encode()).hexdigest().encode() in self.value:
            return 200,'application/json',b'{"curl":true,"dom":true,"pdo_mysql":true}'
        return 404,'text/html',b''

class TestMelonOrigin(unittest.TestCase):
    def test_revocation(self):
        r=Remote();result={};p.measure(r,result,r.send);self.assertEqual(r.writes,1);self.assertTrue(result['revokedKeyDenied']);self.assertIsNone(r.value)
    def test_existing_marker_not_adopted(self):
        r=Remote();r.value=b'other';self.assertRaises(p.d.Stop,p.measure,r,{},r.send);self.assertEqual(r.value,b'other');self.assertEqual(r.writes,0)
    def test_origin_error_still_revokes(self):
        r=Remote();report={}
        def send(key=None):
            code,typ,body=r.send(key)
            return (200,'text/html',b'login') if code==200 else (code,typ,body)
        self.assertRaises(p.d.Stop,p.measure,r,report,send);self.assertTrue(report['grantAbsent'] and report['revokedKeyDenied'])
    def test_modified_marker_not_removed(self):
        r=Remote()
        def send(key=None):
            reply=r.send(key)
            if reply[0]==200:r.value=b'other'
            return reply
        self.assertRaises(p.d.Stop,p.measure,r,{},send);self.assertEqual(r.value,b'other')
    def test_php_gate(self):
        exe=shutil.which('php'); self.assertIsNotNone(exe)
        kw=secrets.token_hex(32); now=int(time.time()); digest=hashlib.sha256(kw.encode()).hexdigest()
        hook=(ROOT/'monitoring/melon_preflight_hook.php.inc').read_text();gw=p.patched((ROOT/'auth/Gateway.php').read_text()); self.assertEqual(gw.count(hook),1);self.assertLess(gw.index('Visibility::administratorOnly('),gw.index(hook))
        with tempfile.TemporaryDirectory() as t:
            wd=Path(t);f=wd/'run.php';g=wd/'Gateway.php';g.write_text(gw);subprocess.run([exe,'-l',str(g)],check=True,stdout=subprocess.DEVNULL)
            f.write_text("<?php namespace Isegye\\Access; class Trial {public function __construct(private string $root){} public function invoke(){ $method=$_SERVER['REQUEST_METHOD'];$path='/ops/melon-trial/runtime_check.php';"+hook+"http_response_code(405);}} (new Trial(__DIR__))->invoke();fwrite(STDERR,(string)http_response_code());")
            env={'PATH':os.environ['PATH'],'REQUEST_URI':p.ROUTE,'REQUEST_METHOD':'POST','CONTENT_LENGTH':'0','HTTPS':'on','HTTP_AUTHORIZATION':'Bearer '+kw}
            def ask(**override):
                q=subprocess.run([exe,str(f)],env=dict(env,**override),capture_output=True,check=True,timeout=5);return int(q.stderr),q.stdout
            file=wd/'.melon-preflight-grant';self.assertEqual(ask(),(404,b''))
            def grant(ts,mode=0o600):file.write_text(f'{ts} {digest}\n');file.chmod(mode)
            grant(now+300); code,body=ask(); data=json.loads(body); self.assertEqual(set(data),p.KEYS); self.assertEqual(code,200 if all(data.values()) else 503)
            if os.getenv('MELON_TEST_REQUIRE_MODULES')=='true':self.assertEqual(code,200)
            for args in ({'REQUEST_METHOD':'GET'},{'HTTPS':'off'},{'HTTP_AUTHORIZATION':''},{'CONTENT_LENGTH':'3'},{'HTTP_TRANSFER_ENCODING':'chunked'}):self.assertEqual(ask(**args),(404,b''))
            self.assertEqual(ask(REQUEST_URI=p.ROUTE+'?x=1'),(405,b''));grant(now-1);self.assertEqual(ask(),(404,b''));grant(now+300,0o644);self.assertEqual(ask(),(404,b''));file.unlink();self.assertEqual(ask(),(404,b''))
