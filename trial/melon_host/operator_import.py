"""Manual one-slot fallback, not an unattended PHP-to-DB trial. Build on a private workstation.
Input manifest: {slotUtc,charts:{melon_top100:{source,sourceSha256},melon_hot100:{source,sourceSha256}}}.
Supply original HTML as melon_top100.html and melon_hot100.html in the private evidence directory.
Requires beautifulsoup4. Does not connect to a host, select a slot, fetch a chart or request credentials.
"""
from datetime import datetime,timezone,timedelta
from pathlib import Path
import base64,hashlib,json,re,argparse,zlib,struct
from bs4 import BeautifulSoup

URL={'melon_top100':'https://www.melon.com/chart/index.htm','melon_hot100':'https://www.melon.com/chart/hot100/index.htm?chartType=D100'}
KST=timezone(timedelta(hours=9))

def sha(b):return hashlib.sha256(b).hexdigest()
def need(ok,msg):
    if not ok: raise ValueError(msg)

def read(d,name,limit):
    p=d/name;need(not p.is_symlink() and p.is_file() and 0<p.stat().st_size<=limit,'Invalid input file: '+name)
    return p.read_bytes()

def validated(d):
    m=json.loads(read(d,'manifest.json',10000));t=datetime.fromisoformat(m['slotUtc'].replace('Z','+00:00'))
    need(t.utcoffset() is not None and not(t.minute or t.second or t.microsecond) and int(t.timestamp())%3600==0 and t.astimezone(KST).hour not in range(1,7),'Invalid or paused slot')
    need(set(m['charts'])==set(URL),'Both charts required'); slot=int(t.timestamp());need(0<slot<10**10,'Unsupported epoch');out={}
    for k,url in URL.items():
        raw=read(d,k+'.html',4000000); meta=m['charts'][k];need(meta['source']==url and meta['sourceSha256']==sha(raw),'Original bytes or source differ')
        soup=BeautifulSoup(raw.decode('utf-8',errors='strict'),'html.parser')
        def one(q):
            v=soup.select(q);need(len(v)==1,'Ambiguous clock');return v[0].get_text(strip=True)
        need(one('.calendar_prid .year')+' '+one('.calendar_prid .hour')==t.astimezone(KST).strftime('%Y.%m.%d %H:%M'),'Wrong source hour')
        nodes=soup.select('tr[data-song-no]');need(len(nodes)==100,'Wrong physical row count');rows=[]
        for n in nodes:
            ident=n['data-song-no'];r=n.select('span.rank');need(len(r)==1 and re.fullmatch(r'[1-9][0-9]{0,15}',ident),'Invalid ID or rank shape');s=r[0].get_text(strip=True);need(re.fullmatch(r'[1-9][0-9]?|100',s),'Invalid rank');rows.append([ident,int(s)])
        rows.sort(key=lambda a:a[1]);need(len({x[0] for x in rows})==100 and [x[1] for x in rows]==list(range(1,101)),'Duplicate or missing row');ranks=json.dumps(rows,separators=(',',':')).encode();out[k]=(raw,ranks)
    return slot,out

def literal(data):
    # MariaDB UNCOMPRESS uses a four-byte little-endian original length + zlib stream.
    packed=struct.pack('<I',len(data))+zlib.compress(data,9)
    return "UNCOMPRESS(FROM_BASE64('"+base64.b64encode(packed).decode('ascii')+"'))"

def render(slot,charts):
    need(type(slot) is int and 0<slot<10**10 and slot%3600==0 and set(charts)==set(URL),'Invalid fixed inputs')
    A='`seirian`.`isegye_melon_trial_attempt`'; C='`seirian`.`isegye_melon_trial_capture`'
    # Exact input provenance stays in a local receipt; no operational feed points at these tables.
    q=['-- OPERATOR-ASSISTED ONLY. Run the identical file twice; third-party or adjacent hours are not substitutes.',
       '-- Embedded chart HTML is private evidence. Do not commit or share this SQL or raw HTML.',
       'DELIMITER $$','BEGIN NOT ATOMIC', ' DECLARE prev INT DEFAULT 0; DECLARE captures INT DEFAULT 0; DECLARE b MEDIUMBLOB; DECLARE r BLOB;',
       ' DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;', ' START TRANSACTION;',
       " IF NOT (BINARY DATABASE() <=> BINARY 'seirian') THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Wrong database'; END IF;",
       " IF (SELECT COUNT(*) FROM information_schema.TABLES WHERE TABLE_SCHEMA='seirian' AND TABLE_NAME IN ('isegye_melon_trial_attempt','isegye_melon_trial_capture') AND TABLE_TYPE='BASE TABLE' AND ENGINE='InnoDB' AND TABLE_COMMENT='isegye:melon-one-slot:shared:v1')<>2 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Trial schema not verified'; END IF;",
       f' SELECT COUNT(*) INTO prev FROM {A} WHERE slot_utc={slot}; SELECT COUNT(*) INTO captures FROM {C} WHERE slot_utc={slot};',
       " IF prev NOT IN (0,2) OR captures<>prev THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Partial or unexpected slot; stop'; END IF;" ]
    for k in URL:
        raw,ranks=charts[k];h,j=sha(raw),sha(ranks);key=f"slot_utc={slot} AND chart='{k}'"
        q += [f' SET b={literal(raw)}, r={literal(ranks)};', f" IF NOT (SHA2(b,256) <=> '{h}') OR NOT (SHA2(r,256) <=> '{j}') OR NOT (JSON_LENGTH(CONVERT(r USING utf8mb4)) <=> 100) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Invalid input bytes'; END IF;",
              ' IF prev=0 THEN',f"  INSERT INTO {A}(slot_utc,chart) VALUES({slot},'{k}');",f"  INSERT INTO {C}(slot_utc,chart,source_sha,ranks_sha,source_bytes,ranks_bytes) VALUES({slot},'{k}','{h}','{j}',b,r);",' END IF;',
              f" IF (SELECT COUNT(*) FROM {A} WHERE {key})<>1 OR (SELECT COUNT(*) FROM {C} WHERE {key} AND source_sha='{h}' AND ranks_sha='{j}' AND SHA2(source_bytes,256)='{h}' AND SHA2(ranks_bytes,256)='{j}')<>1 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Stored content differs; no overwrite'; END IF;"]
    q+=[' COMMIT;',f" SELECT {slot} AS slot_utc, IF(prev=0,'saved','already_saved') AS result, 'operator_assisted_not_scheduler' AS scope;",'END$$','DELIMITER ;',f"SELECT chart,slot_utc,stored_utc,JSON_LENGTH(CONVERT(ranks_bytes USING utf8mb4)) AS rank_count,source_sha,ranks_sha FROM {C} WHERE slot_utc={slot} ORDER BY chart;"]
    return '\n'.join(q)+'\n'

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('private_evidence_directory',type=Path);p.add_argument('new_sql',type=Path);a=p.parse_args();slot,cs=validated(a.private_evidence_directory);out=render(slot,cs)
    import os
    with os.fdopen(os.open(a.new_sql,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600),'w',encoding='utf8') as f:f.write(out)
