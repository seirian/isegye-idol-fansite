"""Turn a verified one-slot call_host receipt into a fixed-schema read-only SQL check.
Use in an independently logged-in MariaDB session. Does not connect or collect anything.
"""
import argparse
from datetime import datetime
import json
from pathlib import Path
import re

CHARTS = ('melon_top100', 'melon_hot100')
SHA = re.compile(r'[a-f0-9]{64}')


def evidence(text):
    if len(text) > 20000:
        raise ValueError('Oversize receipt')
    records = [json.loads(line) for line in text.splitlines()]
    if len(records) != 7 or any(not isinstance(x, dict) for x in records):
        raise ValueError('Incomplete or combined receipt')
    meta, anon, send1, r1, send2, r2, end = records
    if (meta.get('scope') != 'inour_host_trial' or anon != {'anonymousStatus':403}
            or end != {'endpointChecksPassed':True,'databaseIndependentlyVerified':False,
                       'recurringScheduleVerified':False,'productionPublished':False}):
        raise ValueError('Not a completed, unpublished endpoint trial')
    at=datetime.fromisoformat(meta['slot']); started=datetime.fromisoformat(meta['startedUtc'])
    if at.utcoffset() is None or started.utcoffset() is None or at.minute or at.second or at.microsecond:
        raise ValueError('Require an exact, timezone-aware hour')
    slot=int(at.timestamp())
    if not 0<slot<10**10 or slot%3600 or 1<=(slot//3600+9)%24<=6:
        raise ValueError('Disallowed slot')
    times=[started.timestamp()]; pairs={}
    for i,(s,r) in enumerate(((send1,r1),(send2,r2)),1):
        if (s.get('request')!=i or s.get('phase')!='sending' or r.get('request')!=i
                or r.get('http')!=200 or set(r.get('charts',{}))!=set(CHARTS)):
            raise ValueError('Incomplete delivery proof')
        when=datetime.fromisoformat(s['at'])
        if when.utcoffset() is None: raise ValueError('Missing request timezone')
        times.append(when.timestamp())
        for kind in CHARTS:
            row=r['charts'][kind]
            if row.get('rows')!=100 or row.get('state')!=('saved' if i==1 else 'already_saved'):
                raise ValueError('Unexpected replay state')
            pair=tuple(row.get(k,'') for k in ('sourceSha256','ranksSha256'))
            if any(not isinstance(v,str) or not SHA.fullmatch(v) for v in pair) or (i==2 and pairs[kind]!=pair):
                raise ValueError('Invalid or inconsistent receipt digest')
            pairs[kind]=pair
    if times!=sorted(times) or not all(slot<=x<slot+3600 for x in times): raise ValueError('Delivery outside slot')
    return slot,pairs


def render(text):
    slot,pairs=evidence(text)
    expected='\n UNION ALL '.join("SELECT '%s' AS chart, '%s' AS raw_sha, '%s' AS ranks_sha"%(k,*pairs[k]) for k in CHARTS)
    # Source bytes never leave the server. Numeric slot and fixed chart names and SHA regex only.
    return f'''-- One query only. Choose seirian in phpMyAdmin. No database or table is changed.
-- Both expected chart rows must say PASS. This does not prove 72-hour scheduling.
WITH expected AS ({expected}),
cap AS (SELECT * FROM `seirian`.`isegye_melon_trial_capture` WHERE slot_utc={slot}),
att AS (SELECT * FROM `seirian`.`isegye_melon_trial_attempt` WHERE slot_utc={slot}),
counts AS (
 SELECT c.chart, COUNT(*) n, COUNT(DISTINCT jt.song) song_count,
 SUM(CASE WHEN jt.rk=jt.nth AND jt.song REGEXP '^[1-9][0-9]{{0,15}}$' THEN 1 ELSE 0 END) valid_rows
 FROM cap c JOIN JSON_TABLE(CONVERT(c.ranks_bytes USING utf8mb4),'$[*]' COLUMNS(
 nth FOR ORDINALITY, song VARCHAR(40) PATH '$[0]' ERROR ON ERROR, rk INT PATH '$[1]' ERROR ON ERROR)) AS jt ON TRUE GROUP BY c.chart)
SELECT {slot} AS slot_utc,e.chart,COALESCE(cnt.n,0) AS row_count,
 CASE WHEN BINARY DATABASE()=BINARY 'seirian' AND (SELECT COUNT(*) FROM att)=2 AND (SELECT COUNT(*) FROM cap)=2
 AND a.slot_utc IS NOT NULL AND cnt.n=100 AND cnt.song_count=100 AND cnt.valid_rows=100
 AND SHA2(c.source_bytes,256)=e.raw_sha AND c.source_sha=e.raw_sha
 AND SHA2(c.ranks_bytes,256)=e.ranks_sha AND c.ranks_sha=e.ranks_sha THEN 'PASS' ELSE 'FAIL' END AS independent_readback
FROM expected e LEFT JOIN att a ON a.chart=e.chart LEFT JOIN cap c ON c.chart=e.chart LEFT JOIN counts cnt ON cnt.chart=e.chart ORDER BY e.chart;
'''


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('receipt',type=Path);p.add_argument('new_sql_file', type=Path);args=p.parse_args()
    if args.receipt.stat().st_size>20000: p.error('Oversize receipt')
    sql=render(args.receipt.read_text(encoding='utf-8'))
    with args.new_sql_file.open('x',encoding='utf-8') as f: f.write(sql)
