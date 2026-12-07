"""One-off incident inventory: fixed repository/cutoff; no credentials for production."""
import collections
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import urllib.parse
import urllib.request

UTC = dt.timezone.utc
KST = dt.timezone(dt.timedelta(hours=9))
START = dt.datetime(2026, 10, 15, tzinfo=KST)
END = dt.datetime(2026, 12, 8, 0, 10, tzinfo=KST)
REPO = 'seirian/isegye-idol-fansite'
FIELDS = ('id','path','run_attempt','event','head_branch','head_sha','created_at','run_started_at','updated_at','status','conclusion')


def stamp(t):
    return t.astimezone(UTC).isoformat(timespec='seconds').replace('+00:00','Z')


def collect(fetch, start=START, end=END):
    seen = {}
    start, end = start.astimezone(UTC), end.astimezone(UTC)
    while start <= end:
        last = min(start + dt.timedelta(hours=24, seconds=-1), end)
        page, total, part = 1, None, {}
        while True:
            data = fetch(stamp(start) + '..' + stamp(last), page)
            n, rows = data['total_count'], data['workflow_runs']
            if type(n) is not int or not 0 <= n < 1000 or (total is not None and total != n):
                raise ValueError('incomplete/changing listing; do not certify')
            total = n
            for row in rows:
                key = row['id']
                if key in part or key in seen or not stamp(start) <= row['created_at'] <= stamp(last):
                    raise ValueError('duplicate or out-of-window run')
                item = {f: row[f] for f in FIELDS}
                # REST shows the latest attempt. Never project a later rerun/conclusion backwards.
                item['cutoff_conclusion'] = (row['conclusion'] or 'not_terminal') if row['updated_at'] <= stamp(end) else 'unknown_updated_after_cutoff'
                part[key] = item
            if len(part) == n:
                break
            if len(part) > n or len(rows) != 100 or page >= 10:
                raise ValueError('partial or inconsistent page')
            page += 1
        seen.update(part)
        start = last + dt.timedelta(seconds=1)
    return sorted(seen.values(), key=lambda x:(x['created_at'],x['id']))


def main():
    if dt.datetime.now(UTC) < END:
        raise ValueError('cutoff has not elapsed')
    calls = 0
    def fetch(window, page):
        nonlocal calls
        calls += 1
        if calls > 140:
            raise ValueError('fixed one-off API budget exceeded')
        query = urllib.parse.urlencode(dict(created=window, page=page, per_page=100))
        url = f'https://api.github.com/repos/{REPO}/actions/runs?{query}'
        req = urllib.request.Request(url, headers={'Authorization':'Bearer '+os.environ['GH_TOKEN'],'Accept':'application/vnd.github+json','X-GitHub-Api-Version':'2022-11-28'})
        with urllib.request.urlopen(req, timeout=30) as res:
            return json.load(res)
    rows = collect(fetch)
    output = Path('batch-incident-evidence'); output.mkdir(exist_ok=True)
    raw = ''.join(json.dumps(r, separators=(',',':'))+'\n' for r in rows).encode()
    (output/'run-index.jsonl').write_bytes(raw)
    by_day, by_workflow = {}, {}
    for r in rows:
        day = dt.datetime.fromisoformat(r['created_at'].replace('Z','+00:00')).astimezone(KST).date().isoformat()
        for key, group in [(day,by_day),(r['path'],by_workflow)]:
            group.setdefault(key,collections.Counter())[r['cutoff_conclusion']] += 1
    schedule = [r for r in rows if r['event']=='schedule']
    summary = dict(start=START.isoformat(),end=END.isoformat(),runs=len(rows),scheduled=len(schedule),first_scheduled=schedule[0] if schedule else None,api_calls=calls,index_sha256=hashlib.sha256(raw).hexdigest(),daily=by_day,workflows=by_workflow,scope='API-visible run metadata; not archived logs, individual attempts, or publication receipts')
    (output/'summary.json').write_text(json.dumps(summary,indent=2)+'\n')
    print(json.dumps({k:v for k,v in summary.items() if k not in ('workflows','daily')}))
    print('cutoff execution conclusions:',dict(collections.Counter(r['cutoff_conclusion'] for r in rows)))


if __name__ == '__main__':
    main()
