"""CI-only scheduled loopback client + HTTPS/CGI harness; never install on hosting."""
import hashlib, http.client, http.server, json, os, pathlib, secrets, shutil, ssl, subprocess, threading, time
from datetime import datetime, timezone
from bs4 import BeautifulSoup

HERE=pathlib.Path(__file__).resolve().parent
ROOT=HERE.parents[1]; OUT=ROOT/'melon-trial-evidence'; OUT.mkdir(exist_ok=True)
def save(name,data): (OUT/name).write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n')
def require(ok,msg):
    if not ok: raise RuntimeError(msg)
def run(*args,input=None): return subprocess.check_output(args,input=input)
def sql(query): return run('docker','exec','-i','melon-one-slot-db','mariadb','--socket=/trial-sock/mysql.sock','-N','-B','-uroot','melon_trial',input=query.encode()).decode().strip()

def main():
    root=pathlib.Path(os.environ['TRIAL_TEMP']); root.mkdir(exist_ok=True)
    pwd=secrets.token_hex(24); token=secrets.token_hex(32)
    sql((HERE/'schema.sql').read_text()+f"\nCREATE USER 'capture'@'localhost' IDENTIFIED BY '{pwd}'; GRANT SELECT,INSERT ON melon_trial.* TO 'capture'@'localhost';")
    print('trial database version:',sql('SELECT VERSION()'),flush=True)
    run('openssl','req','-new','-x509','-newkey','rsa:2048','-nodes','-days','1','-subj','/CN=localhost','-addext','subjectAltName=DNS:localhost','-keyout',str(root/'key.pem'),'-out',str(root/'cert.pem'))
    target=int(time.time())+7; slot=target//3600*3600
    require((slot+9*3600)//3600%24 not in range(1,7),'night pause');require(target-slot<3500,'insufficient slot time')
    cgi=os.environ.get('TRIAL_PHP_CGI') or shutil.which('php-cgi'); require(cgi,'php-cgi missing')
    appenv={'PATH':os.environ['PATH'],'MELON_TRIAL_SLOT':str(slot),'MELON_TRIAL_TOKEN':token,'MELON_TRIAL_DB':'melon_trial','MELON_TRIAL_USER':'capture','MELON_TRIAL_PASSWORD':pwd,'MELON_TRIAL_SOCKET':str(root/'sock/mysql.sock')}
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self,*args): pass
        def invoke(self):
            if self.path!='/capture': self.send_error(404);return
            env={**appenv,'REDIRECT_STATUS':'200','GATEWAY_INTERFACE':'CGI/1.1','SERVER_PROTOCOL':'HTTP/1.1','REQUEST_METHOD':self.command,'REQUEST_URI':'/capture','SCRIPT_NAME':'/capture','SCRIPT_FILENAME':str(HERE/'index.php'),'HTTPS':'on','HTTP_AUTHORIZATION':self.headers.get('Authorization',''),'CONTENT_LENGTH':'0','QUERY_STRING':''}
            output=subprocess.run([cgi],env=env,input=b'',capture_output=True,timeout=40,check=True).stdout
            head,body=output.split(b'\r\n\r\n',1); status=200
            for line in head.split(b'\r\n'):
                if line.lower().startswith(b'status:'):status=int(line.split()[1])
            self.send_response(status);self.send_header('Content-Type','application/json');self.end_headers();self.wfile.write(body)
        do_POST=do_GET=invoke
    server=http.server.ThreadingHTTPServer(('127.0.0.1',0),Handler); tls=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); tls.load_cert_chain(root/'cert.pem',root/'key.pem');server.socket=tls.wrap_socket(server.socket,server_side=True)
    threading.Thread(target=server.serve_forever,daemon=True).start(); clientctx=ssl.create_default_context(cafile=str(root/'cert.pem'))
    def call(method,auth):
        c=http.client.HTTPSConnection('localhost',server.server_port,context=clientctx,timeout=45)
        try:
            c.request(method,'/capture',body=b'',headers={'Authorization':'Bearer '+auth}); r=c.getresponse();return r.status,json.loads(r.read())
        finally:c.close()
    require(call('GET',token)[0]==405 and call('POST','bad')[0]==403,'authentication/verb boundary'); require(sql('SELECT COUNT(*) FROM melon_trial_attempt')=='0','denial must be side effect free')
    stamp=lambda epoch:datetime.fromtimestamp(epoch,timezone.utc).isoformat()
    result={'scope':'ephemeral github runner; local TLS, CGI and MariaDB. NOT Inour. NOT production.','dbVersion':sql('SELECT VERSION()'),'targetAt':stamp(target),'slotAt':stamp(slot),'schedule':'one-shot client timer, not a recurring scheduler','unauthorizedAndGetDenied':True,'productionPublished':False}
    save('receipt.json',result); time.sleep(max(0,target-time.time()));result['sentAt']=stamp(time.time());result['firstStatus'],result['first']=call('POST',token);save('receipt.json',result)
    q='SELECT chart,source_sha,ranks_sha,stored_utc FROM melon_trial_capture ORDER BY chart'; before=sql(q); attempts_before=sql('SELECT COUNT(*) FROM melon_trial_attempt');result['secondStatus'],result['second']=call('POST',token);after=sql(q); attempts_after=sql('SELECT COUNT(*) FROM melon_trial_attempt'); result.update(attemptsBefore=int(attempts_before),attemptsAfter=int(attempts_after),noAdditionalDbWrite=(before==after and attempts_before==attempts_after),independentChecks={});save('receipt.json',result)
    for kind in ('melon_top100','melon_hot100'):
        a=result['first'].get('charts',{}).get(kind,{});b=result['second'].get('charts',{}).get(kind,{})
        if a.get('state')!='saved' or b.get('state')!='already_saved':continue
        line=sql(f"SELECT HEX(source_bytes),HEX(ranks_bytes),source_sha,ranks_sha,slot_utc FROM melon_trial_capture WHERE chart='{kind}'")
        raw,ranks,s,r,epoch=line.split('\t');raw=bytes.fromhex(raw);ranks=bytes.fromhex(ranks); rows=json.loads(ranks); soup=BeautifulSoup(raw,'html.parser'); source_nodes=soup.select('tr[data-song-no]'); observed=sorted([[n['data-song-no'],int(n.select_one('span.rank').get_text(strip=True))] for n in source_nodes],key=lambda v:v[1]); clock=soup.select_one('.calendar_prid .year').get_text(strip=True)+' '+soup.select_one('.calendar_prid .hour').get_text(strip=True)
        require(int(epoch)==slot and clock==time.strftime('%Y.%m.%d %H:%M',time.gmtime(slot+9*3600)) and rows==observed and len(set(x[0] for x in rows))==100 and [x[1] for x in rows]==list(range(1,101)),'independent data mismatch')
        require(hashlib.sha256(raw).hexdigest()==s==a['sourceSha256']==b['sourceSha256'] and hashlib.sha256(ranks).hexdigest()==r==a['ranksSha256']==b['ranksSha256'],'digest mismatch');(OUT/(kind+'.json')).write_bytes(ranks);result['independentChecks'][kind]={'matched':100,'sourceHourKst':clock,'rawBytes':len(raw)};save('receipt.json',result)
    result['passed']=(result['noAdditionalDbWrite'] and result['firstStatus']==result['secondStatus']==200 and len(result['independentChecks'])==2 and attempts_after=='2'); save('receipt.json',result); print(json.dumps(result),flush=True); server.shutdown();require(result['passed'],'one-slot criteria not satisfied')
if __name__=='__main__':main()
