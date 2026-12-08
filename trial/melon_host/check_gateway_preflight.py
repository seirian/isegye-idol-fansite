"""No host credential. Local CGI tests are not confirmation of production modules."""
from pathlib import Path
from tempfile import TemporaryDirectory
import hashlib, http.client, json, os, secrets, shutil, subprocess, time
from gateway_preflight import PATH, ROOT, candidate, compose, current_gateway


def origin():
    c=http.client.HTTPSConnection('isegye-idol.kr',443,timeout=12)
    try:
        c.request('POST',PATH,body=b'',headers={'Content-Length':'0','User-Agent':'ISEGYE-OneSlot-Route-Check/1','Cache-Control':'no-store'})
        r=c.getresponse(); b=r.read(16385)
        return {'status':r.status,'contentType':r.getheader('Content-Type','').split(';')[0],'standardMethodDenial':b.strip()==b'Method not allowed','redirectFollowed':False,'credentialSent':False,'capabilitiesVerified':False}
    except OSError as e:
        return {'errorType':type(e).__name__,'credentialSent':False,'capabilitiesVerified':False}
    finally: c.close()


def rehearsal(directory, report):
    cgi=shutil.which('php-cgi') or shutil.which('php-cgi8.3'); assert cgi, 'php-cgi missing'
    src=(ROOT/'auth/Gateway.php').read_text(); probe=(Path(__file__).parent/'runtime_check.php').read_text()
    try: compose(src,probe+'// modified')
    except ValueError: pass
    else: raise AssertionError('Modified handler accepted')
    for f in ('Store.php','Visibility.php'):
        shutil.copyfile(ROOT/'auth'/f,directory/f)
    candidates=list(ROOT.rglob('public-view-policy.json')); assert candidates,'No access policy'
    shutil.copyfile(next((p for p in candidates if p.parent==ROOT/'auth'),candidates[0]),directory/'public-view-policy.json')
    private=directory/'.auth-private'; private.mkdir(mode=0o700)
    for name,body in [('accounts.lock',''),('accounts.json','{"schema":1,"administrator":null,"accounts":{}}')]:
        p=private/name;p.write_text(body);p.chmod(0o600)
    account_before=(private/'accounts.json').read_bytes()
    entry=directory/'entry.php';entry.write_text('''<?php
require __DIR__.'/Store.php';require __DIR__.'/Gateway.php';
$gateway=new \\Isegye\\Access\\Gateway(__DIR__,__DIR__,['siteKey'=>base64_encode(str_repeat('x',32)),'adminEmailDigest'=>str_repeat('0',64),'clientId'=>'123-local.apps.googleusercontent.com','origin'=>'https://isegye-idol.kr']);$gateway->run();
''')
    token=secrets.token_hex(32); expires=str(int(time.time())+600)
    def ask(**overrides):
        flags=overrides.pop('_flags',[])
        env={'PATH':'/usr/bin:/bin','REDIRECT_STATUS':'200','GATEWAY_INTERFACE':'CGI/1.1','SCRIPT_FILENAME':str(entry),'SCRIPT_NAME':'/access.php','REQUEST_URI':PATH,'REQUEST_METHOD':'POST','SERVER_PROTOCOL':'HTTP/1.1','HTTP_HOST':'isegye-idol.kr','HTTPS':'on','SERVER_PORT':'443','CONTENT_LENGTH':'0','HTTP_AUTHORIZATION':'Bearer '+token,'MELON_PREFLIGHT_TOKEN':token,'MELON_PREFLIGHT_EXPIRES':expires}
        env.update(overrides);p=subprocess.run([cgi,*flags],env=env,input=b'',stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=8,check=True)
        headers,sep,body=p.stdout.replace(b'\r\n',b'\n').partition(b'\n\n');assert sep and token.encode() not in p.stdout and not p.stderr, 'CGI emitted diagnostics'
        status=next((int(line.split()[1]) for line in headers.splitlines() if line.lower().startswith(b'status:')),200)
        return status,body
    selected=[('auth_status',{'REQUEST_URI':'/auth/status','REQUEST_METHOD':'GET'}),('ordinary_post',{'REQUEST_URI':'/ops/melon-trial/not-a-route'}),('encoded_alias',{'REQUEST_URI':PATH.replace('runtime','%72untime')}),('query_alias',{'REQUEST_URI':PATH+'?x=1','QUERY_STRING':'x=1'})]
    gateway=directory/'Gateway.php';gateway.write_text(current_gateway(src)); before={k:ask(**v) for k,v in selected}
    code,_=ask();assert code in (401,403,404,405), code;report['baselineCgiPost']=code
    gateway.write_text(candidate()); report['candidateSha256']=hashlib.sha256(gateway.read_bytes()).hexdigest()
    subprocess.run(['php','-l',str(gateway)],check=True,stdout=subprocess.DEVNULL)
    cases={};report['cgiCases']=cases
    for k,v in selected:
        assert ask(**v)==before[k], k;cases[k]='unchanged'
    for k,extra in [('no_token',{'HTTP_AUTHORIZATION':''}),('wrong_token',{'HTTP_AUTHORIZATION':'Bearer wrong'}),('unarmed',{'MELON_PREFLIGHT_TOKEN':''}),('expired',{'MELON_PREFLIGHT_EXPIRES':'1'}),('far_future',{'MELON_PREFLIGHT_EXPIRES':str(int(time.time())+4800)}),('wrong_method',{'REQUEST_METHOD':'GET'}),('nonempty_body',{'CONTENT_LENGTH':'1'}),('transfer_encoding',{'HTTP_TRANSFER_ENCODING':'chunked'})]:
        code,b=ask(**extra);assert (code,b)==(404,b''), (k,code);cases[k]=code
    code,b=ask(); modules=json.loads(b);assert code==200 and modules=={'curl':True,'dom':True,'pdo_mysql':True};cases['armed']=code;report['localModulesOnly']=modules
    code,b=ask(_flags=['-n']);modules=json.loads(b);assert code==503 and all(v is False for v in modules.values()) and len(modules)==3;cases['modules_missing']=code
    assert (private/'accounts.json').read_bytes()==account_before and set(x.name for x in private.iterdir())=={'accounts.lock','accounts.json'}
    gateway.write_text(current_gateway(src));assert ask()[0]==report['baselineCgiPost'];cases['restored_baseline']=report['baselineCgiPost']
    report['localRehearsal']='passed'

if __name__=='__main__':
    report={'run':os.getenv('GITHUB_RUN_ID'),'attempt':os.getenv('GITHUB_RUN_ATTEMPT'),'head':os.getenv('GITHUB_SHA'),'hostWriteAttempted':False,'productionCapabilityResult':None,'originAnonymousPost':origin()}
    try:
        with TemporaryDirectory() as t: rehearsal(Path(t),report)
    finally:
        Path('preflight-rehearsal.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report,sort_keys=True))
