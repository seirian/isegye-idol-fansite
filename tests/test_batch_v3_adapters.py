"""Real subprocess/isolation tests; no external sources or live writes."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock
import ast
import base64
import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from batch_v3 import adapters as a


MUSIC = '''
from datetime import datetime, timezone
def discover(now=None):
    now = now or datetime.now(timezone.utc)
    return {"schemaVersion":1,"generatedAt":now.isoformat(),"rows":[],
        "sources":{k:{"state":"ok","verificationErrors":0} for k in
        ("c1","c2","c4","c12","c13","c14","c15","c17","c27")}}
def validate(rows): return rows
'''


class IsolatedAdapters(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="v3-adapter-test-")
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.repo = self.root / "repository"
        (self.repo / "scripts").mkdir(parents=True)
        for module in a.SOURCE_MODULES:
            (self.repo / "scripts" / (module + ".py")).write_text("")
        self.write("daily_music", MUSIC)
        self.due = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)

    def write(self, module, source):
        (self.repo / "scripts" / (module + ".py")).write_text(source)

    def run_adapter(self, name="music", **kwargs):
        return a.run_adapter(name, self.repo, self.due, **kwargs)

    def captures(self):
        return {"sourceType": "melon_public_full_chart", "checkedAt": datetime.now(timezone.utc).isoformat(),
                "charts": {kind: {"source": url, "sourceAt": self.due.isoformat(), "responseSha256": "a" * 64,
                                  "rows": [[str(i), i] for i in range(1, 101)]}
                           for kind, url in a.CHARTS.items()}}

    def albums_fixture(self, *, asset=True):
        """Use the actual daily orchestration/health and actual merge algorithm;
        replace only provider I/O with deterministic collection fixtures."""
        scripts = Path(a.__file__).resolve().parents[1]
        self.write("daily_albums", (scripts / "daily_albums.py").read_text())
        self.write("album_releases", '''
def load_catalog(*args): return {"songs":[{"id":"in-chart"},{"id":"out-chart"}]}
def releases(*args): return [{"melonAlbumId":"10","title":"Album","tracks":[{"id":"in-chart","title":"Track One"}]}]
''')
        self.write("collect_album_insights", '''
from datetime import datetime,timezone
def collect(previous,include_apple_chart=True):
    assert include_apple_chart is False
    return {"schemaVersion":1,"generatedAt":datetime.now(timezone.utc).isoformat(),
            "tracks":{"in-chart":{},"out-chart":{}},"providers":{}}
''')
        source = (scripts / "collect_album_domestic.py").read_text()
        merge = ast.get_source_segment(source, next(n for n in ast.parse(source).body if isinstance(n, ast.FunctionDef) and n.name == "merge"))
        self.write("collect_album_domestic", '''
from datetime import datetime,timezone,timedelta
from pathlib import Path
import hashlib
def norm(value): return value.lower().replace(" ","")
''' + merge + '''
def collect(data,previous,chart_kinds=None):
    assert chart_kinds == set(), "must not request charts a second time"
    raw=b"RIFF\\x04\\x00\\x00\\x00WEBPfixture"
    sha=hashlib.sha256(raw).hexdigest();path="albums/asset-cache/"+sha+".webp"
    if WRITE_ASSET:
        Path(path).parent.mkdir(parents=True,exist_ok=True);Path(path).write_bytes(raw)
    data["assets"]={"covers":{sha:{"sha256":sha,"path":path}},"brands":{}}
    stamp=datetime.now(timezone.utc).isoformat()
    for sid,track,title in (("in-chart","1","Track One"),("out-chart","999","Track Two")):
        data["tracks"][sid]["melon"]={"trackId":track,"albumId":"10","album":"Album","title":title,
              "artist":"ISEGYE IDOL","checkedAt":stamp,"state":"ok"}
        data["tracks"][sid]["artwork"]={"asset":sha}
    return data
'''.replace("WRITE_ASSET", repr(asset)))
        self.write("collect_album_records", 'def collect(data,previous): data["recordsRefreshed"]=True;return data\n')
        self.write("collect_album_peak_dates", '''
def envelope_ok(*args): return False
def verified_records(*args): return {}
def envelope(*args): return {}
''')
        self.write("collect_album_melon_record", 'def reusable(*args): return False\n')
        self.write("collect_album_peak_fallback", 'def reusable(*args): return False\n')
        self.write("rebels_melon_backfill", '''
from datetime import datetime,timezone
END=datetime(2020,1,1,tzinfo=timezone.utc)
def apply(*args,**kwargs): raise AssertionError("no REBELS fixture")
''')
        self.write("album_history_backfill", 'def reuse_published(data,previous): return data\n')

    def playground_fixture(self, *, configured=True, body_available=True):
        """Actual collector/bank/reserve code; replace external reads only."""
        scripts = Path(a.__file__).resolve().parents[1]
        for name in ("collect_playground", "playground_bank", "playground_pipeline", "build_playground"):
            self.write(name, (scripts / (name + ".py")).read_text())
        for rel in a.DATA_FILES:
            if rel.startswith("playground/"):
                path = self.repo / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes((scripts.parent / rel).read_bytes())
        with (self.repo / "scripts/collect_playground.py").open("a") as file:
            file.write('''
def rows(diagnostics=None):
    if diagnostics is not None: diagnostics.update(inputRows=0,eligibleRows=0)
    return []
def discover_references():
    return {"21721901":{"url":"https://cafe.naver.com/steamindiegame/21721901","title":"Fixture public reference"}}, WARNINGS
def check_reference_bodies(found,previous,now):
    row={**found["21721901"],"checkedAt":now.isoformat(),"state":"body_checked",
         "bodySha256":"a"*64,"publication":"candidate_only","questionMarkers":1}
    if BODY_AVAILABLE:
        return {"21721901":row},[row]
    return previous,[{"state":"unread"}]
'''.replace("WARNINGS", "[]" if configured else "['naver_search_not_configured']").replace("BODY_AVAILABLE", repr(body_available)))

    def test_real_child_collects_without_modifying_original_sources(self):
        source = self.repo / "scripts/daily_music.py"
        before = source.read_bytes()
        result = self.run_adapter()
        self.assertEqual(result.outcome, "collected", result)
        self.assertTrue(result.completeness)
        self.assertEqual(source.read_bytes(), before)
        self.assertFalse((self.repo / "adapter-result.json").exists())
        self.assertFalse(result.evidence["publicationPerformed"])
        self.assertFalse(result.evidence["productionCutoverQualified"])
        self.assertIsNotNone(result.source_at.utcoffset())

    def test_ambient_production_credentials_and_python_hooks_are_not_inherited(self):
        self.write("daily_music", MUSIC + '''
original_discover = discover
def discover(now=None):
    import os
    value = original_discover(now)
    value["ambientPresent"] = {k: bool(os.getenv(k)) for k in
        ("GH_TOKEN","GITHUB_TOKEN","ISEGYE_SFTP_PASSWORD","ISEGYE_GOOGLE_CLIENT_ID","PYTHONPATH","HOME")}
    return value
''')
        with mock.patch.dict(os.environ, {"GH_TOKEN": "must-not-leak", "ISEGYE_SFTP_PASSWORD": "must-not-leak",
                                         "PYTHONPATH": "/untrusted", "ISEGYE_GOOGLE_CLIENT_ID": "must-not-leak"}):
            result = self.run_adapter()
        self.assertEqual(result.outcome, "collected", result)
        self.assertFalse(any(json.loads(result.payload)["data"]["ambientPresent"].values()))
        self.assertNotIn(b"must-not-leak", result.payload)

    def test_explicit_credentials_are_allowlisted(self):
        result = self.run_adapter(source_credentials={"ISEGYE_SFTP_PASSWORD": "never-forward"})
        self.assertEqual(result.outcome, "failed")
        self.assertNotIn(b"never-forward", result.payload)
        env = a._environment(self.root, {"ISEGYE_NAVER_CLIENT_ID": "source-only"})
        self.assertEqual(env["ISEGYE_NAVER_CLIENT_ID"], "source-only")
        self.assertNotIn("GH_TOKEN", env)

    def test_explicit_browser_cache_propagates_without_ambient_credentials_or_executable(self):
        browser = self.root / "playwright"
        binary = browser / "chromium-1234/chrome-linux/chrome"
        binary.parent.mkdir(parents=True)
        binary.write_text("#!/bin/false\n")
        binary.chmod(0o755)
        self.write("daily_music", MUSIC + '''
original=discover
def discover(now=None):
    import os
    value=original(now)
    value["browserPath"]=os.getenv("PLAYWRIGHT_BROWSERS_PATH")
    value["ambientPresent"]={key:bool(os.getenv(key)) for key in
       ("CHROMIUM_PATH","GH_TOKEN","ISEGYE_SFTP_PASSWORD")}
    return value
''')
        with mock.patch.dict(os.environ, {"PLAYWRIGHT_BROWSERS_PATH": "/wrong/inherited",
                                         "CHROMIUM_PATH": "/arbitrary/executable", "GH_TOKEN": "never-forward",
                                         "ISEGYE_SFTP_PASSWORD": "never-forward"}):
            result = self.run_adapter(browser_path=browser)
        self.assertEqual(result.outcome, "collected", result)
        data = json.loads(result.payload)["data"]
        self.assertEqual(data["browserPath"], str(browser))
        self.assertFalse(any(data["ambientPresent"].values()))
        self.assertNotIn(b"never-forward", result.payload)
        self.assertNotIn("PLAYWRIGHT_BROWSERS_PATH", a._environment(self.root, None))

    def test_browser_executable_unrelated_directory_and_symlink_are_rejected(self):
        cache = self.root / "browser-cache"
        binary = cache / "chromium-1234/chrome-linux/chrome"
        binary.parent.mkdir(parents=True)
        binary.write_text("#!/bin/false\n")
        binary.chmod(0o755)
        link = self.root / "browser-link"
        link.symlink_to(cache, target_is_directory=True)
        with mock.patch.object(a, "_run_process") as run:
            for value in ("relative/cache", self.repo, binary, link):
                with self.subTest(value=str(value)):
                    self.assertEqual(self.run_adapter(browser_path=value).outcome, "failed")
            run.assert_not_called()

    def test_absolute_outside_write_is_blocked_by_real_child(self):
        sentinel = self.root / "production-sentinel"
        sentinel.write_text("unchanged")
        self.write("daily_music", MUSIC + f'''
def discover(now=None):
    from pathlib import Path
    Path({str(sentinel)!r}).write_text("unauthorized")
''')
        result = self.run_adapter()
        self.assertEqual(result.outcome, "failed")
        self.assertEqual(sentinel.read_text(), "unchanged")
        self.assertIn({"code": "PermissionError"}, result.errors)
        self.assertNotIn(str(sentinel).encode(), result.payload)

    def test_publish_modules_are_not_available_to_collector(self):
        self.write("publish_daily_music", 'raise RuntimeError("writer should never load")')
        self.write("daily_music", "import publish_daily_music\n" + MUSIC)
        result = self.run_adapter()
        self.assertEqual(result.outcome, "prerequisite_missing")
        self.assertIn({"code": "ModuleNotFoundError"}, result.errors)
        self.assertNotIn(b"writer should never load", result.payload)

    def test_git_or_arbitrary_subprocess_is_blocked(self):
        self.write("daily_music", MUSIC + '''
def discover(now=None):
    import subprocess
    subprocess.run(["git", "--version"], check=True)
''')
        result = self.run_adapter()
        self.assertEqual(result.outcome, "failed")
        self.assertIn({"code": "PermissionError"}, result.errors)

    def test_timeout_is_failure_and_never_a_complete_payload(self):
        self.write("daily_music", "import time\ndef discover(): time.sleep(60)\n")
        started = time.monotonic()
        result = self.run_adapter(timeout_seconds=0.2)
        self.assertLess(time.monotonic() - started, 8)
        self.assertEqual(result.outcome, "timed_out")
        self.assertFalse(result.completeness)
        self.assertIsNone(result.source_at)

    @unittest.skipUnless(os.name == "posix", "process group verification is POSIX-specific")
    def test_timeout_terminates_the_process_group(self):
        pid_file = self.root / "descendant.pid"
        heartbeat = self.root / "descendant-heartbeat"
        descendant = ("from pathlib import Path\nimport time\n"
                      "for tick in range(1000):\n"
                      f"    Path({str(heartbeat)!r}).write_text(str(tick))\n"
                      "    time.sleep(0.02)\n")
        code = (
            "import subprocess,sys,time;from pathlib import Path;"
            f"p=subprocess.Popen([sys.executable,'-c',{descendant!r}]);"
            f"Path({str(pid_file)!r}).write_text(str(p.pid));time.sleep(60)"
        )
        result = a._run_process([sys.executable, "-c", code], self.root, {"PATH": os.defpath}, 0.4)
        self.assertIsNone(result)
        self.assertTrue(pid_file.exists())
        self.assertTrue(heartbeat.exists())
        stopped_at = heartbeat.read_text()
        time.sleep(0.15)
        self.assertEqual(heartbeat.read_text(), stopped_at, "descendant still running after timeout")

    @unittest.skipUnless(sys.platform == "linux", "PDEATHSIG verification requires Linux")
    def test_abrupt_parent_death_terminates_collector_and_its_descendant(self):
        self.write("daily_music", '''
import os,time
from pathlib import Path
import json
def discover():
    descendant=os.fork()
    role="collector" if descendant else "descendant"
    if descendant:
        Path("owned-pids.json").write_text(json.dumps([os.getpid(),descendant]))
    count=0
    while True:
        temporary=Path(role+"-heartbeat.next")
        temporary.write_text(str(count));temporary.replace(role+"-heartbeat")
        count+=1;time.sleep(0.03)
''')
        scripts = str(Path(a.__file__).resolve().parents[1])
        registry = self.root / "isolated-workspace"
        code = f'''
import sys
from datetime import datetime,timezone
from pathlib import Path
sys.path.insert(0,{scripts!r})
from batch_v3 import adapters
original=adapters._run_process
def record_workspace(command,work,env,timeout):
    Path(sys.argv[2]).write_text(str(work))
    return original(command,work,env,timeout)
adapters._run_process=record_workspace
adapters.run_adapter("music",sys.argv[1],datetime.now(timezone.utc),timeout_seconds=40)
'''
        parent = subprocess.Popen([sys.executable, "-c", code, str(self.repo), str(registry)],
                                  env={"PATH": os.defpath}, stdin=subprocess.DEVNULL,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                  start_new_session=True)
        owned, work = [], None

        def heartbeats():
            return tuple((work / (role + "-heartbeat")).read_text() for role in ("collector", "descendant"))

        try:
            until = time.monotonic() + 5
            while time.monotonic() < until:
                if registry.exists():
                    candidate = Path(registry.read_text())
                    if candidate.is_absolute() and candidate.name.startswith("isegye-v3-collector-"):
                        work = candidate
                    if work and all((work / (role + "-heartbeat")).is_file() for role in ("collector", "descendant")):
                        owned = json.loads((work / "owned-pids.json").read_text())
                        break
                time.sleep(0.02)
            self.assertGreaterEqual(len(owned), 2, "fixture did not create an isolated child and descendant")
            before = heartbeats()
            time.sleep(0.15)
            self.assertTrue(all(a != b for a, b in zip(before, heartbeats())), "both fixture processes must be active")
            os.kill(parent.pid, signal.SIGKILL)  # Parent cannot run cleanup.
            parent.wait(timeout=3)
            until = time.monotonic() + 3
            stopped = False
            while time.monotonic() < until:
                stopped_at = heartbeats()
                time.sleep(0.2)
                if heartbeats() == stopped_at:
                    stopped = True
                    break
            self.assertTrue(stopped, "orphan collector/browser process still writes heartbeats")
            time.sleep(0.2)
            self.assertEqual(heartbeats(), stopped_at)
        finally:
            if parent.poll() is None:
                os.killpg(parent.pid, signal.SIGKILL)
                parent.wait(timeout=3)
            if owned:
                try:
                    os.killpg(owned[0], signal.SIGKILL)
                except ProcessLookupError:
                    pass
            if work:
                shutil.rmtree(work, ignore_errors=True)

    def test_old_or_naive_collection_clock_cannot_be_relabelled(self):
        for clock in ("2020-01-01T00:00:00+00:00", "2026-12-01T00:00:00"):
            with self.subTest(clock=clock):
                self.write("daily_music", MUSIC + f'''
original_discover=discover
def discover(now=None):
    value=original_discover(now);value["generatedAt"]={clock!r};return value
''')
                result = self.run_adapter()
                self.assertEqual(result.outcome, "failed")
                self.assertFalse(result.completeness)

    def test_one_missing_or_partial_music_source_remains_incomplete(self):
        self.write("daily_music", MUSIC + '''
original_discover=discover
def discover(now=None):
    value=original_discover(now);value["sources"]["c1"]["state"]="partial";return value
''')
        result = self.run_adapter()
        self.assertEqual(result.outcome, "incomplete")
        self.assertIn({"code": "music_source_incomplete", "source": "c1"}, result.errors)

    def test_source_inventory_is_exact(self):
        self.write("daily_music", MUSIC + '''
original_discover=discover
def discover(now=None):
    value=original_discover(now);value["sources"].pop("c1");return value
''')
        result = self.run_adapter()
        self.assertEqual(result.outcome, "incomplete")
        self.assertIn({"code": "music_source_inventory_incomplete"}, result.errors)

    def test_no_secret_or_raw_exception_text_returned(self):
        self.write("daily_music", 'def discover(): raise RuntimeError("password=example-must-not-leak")\n')
        result = self.run_adapter()
        self.assertEqual(result.outcome, "failed")
        self.assertNotIn(b"example-must-not-leak", result.payload)
        self.assertIn({"code": "RuntimeError"}, result.errors)

    def test_unknown_adapter_and_production_never_spawn(self):
        with mock.patch.object(a, "_run_process") as run:
            for name in ("production", "deploy_daily", "../publish_daily_music"):
                result = self.run_adapter(name)
                self.assertEqual(result.outcome, "unsupported")
                self.assertFalse(result.completeness)
            run.assert_not_called()

    def test_source_copy_excludes_git_env_and_writers(self):
        (self.repo / ".env").write_text("SFTP=not-copied")
        (self.repo / ".git").mkdir()
        self.write("deploy_google_access", "raise AssertionError('not copied')")
        destination = self.root / "workspace"
        destination.mkdir()
        digest = a._copy_source(self.repo, destination)
        self.assertRegex(digest, r"^[0-9a-f]{64}$")
        self.assertFalse((destination / ".git").exists())
        self.assertFalse((destination / ".env").exists())
        self.assertFalse((destination / "scripts/deploy_google_access.py").exists())

    def test_symlink_source_rejected_before_execution(self):
        path = self.repo / "scripts/daily_music.py"
        path.unlink()
        path.symlink_to(self.root / "outside.py")
        (self.root / "outside.py").write_text(MUSIC)
        with mock.patch.object(a, "_run_process") as run:
            result = self.run_adapter()
            self.assertEqual(result.outcome, "failed")
            run.assert_not_called()

    def test_catalog_missing_api_key_is_not_complete_recent_replay(self):
        self.write("refresh_catalog_videos", '''
from datetime import datetime,timezone
def channels(): return [{"key":"c"+str(i),"channelId":"channel"+str(i)} for i in range(22)]
def collect(previous):
    assert previous=={}, "must not replay an old catalog"
    return {"schemaVersion":2,"checkedAt":datetime.now(timezone.utc).isoformat(),"channels":
        [dict(c,status="ok",coverageComplete=False,videos=[]) for c in channels()]}
''')
        result = self.run_adapter("catalog")
        self.assertEqual(result.outcome, "prerequisite_missing")
        self.assertEqual(result.evidence["freshChannels"], 22)
        self.assertFalse(result.evidence["fullHistoryComplete"])
        self.assertFalse(result.evidence["repositoryCatalogReplayed"])

    def test_schedule_incomplete_public_window_is_not_complete(self):
        self.write("refresh_reviewed_cafe", 'def run(): return {"fresh":True}\n')
        self.write("schedule_feed", '''
def collect(*,cafe_review,now):
    assert cafe_review["fresh"]
    return {"generatedAt":now,"sources":[]}
def validate(value): return value
''')
        self.write("schedule_health", '''
def assess(value,now=None):
    return {"state":"partial","sources":{"cafe-members":{}},"incompleteSources":["cafe-members"]}
''')
        result = self.run_adapter("schedule")
        self.assertEqual(result.outcome, "incomplete")
        self.assertIn({"code": "schedule_source_incomplete", "source": "cafe-members"}, result.errors)

    def test_weekly_composition_rejection_keeps_fresh_inputs(self):
        self.write("refresh_reviewed_cafe", 'def run(): return {"fresh":True}\n')
        self.write("schedule_feed", '''
def collect(*,cafe_review,now): return {"generatedAt":now,"sources":[]}
def validate(value): return value
''')
        self.write("schedule_health", '''
def assess(value,now=None): return {"state":"complete","sources":{},"incompleteSources":[]}
''')
        self.write("monthly_history", '''
def combine_inputs(fresh):
    assert fresh["cadence"]=="weekly"
    assert fresh["schedule"]["generatedAt"]==fresh["music"]["generatedAt"]
    raise ValueError("rejected-boundary-with-private-details")
''')
        result = self.run_adapter("history")
        self.assertEqual(result.outcome, "incomplete")
        body = json.loads(result.payload)
        self.assertIn("inputs", body["data"])
        self.assertEqual(body["data"]["inputs"]["cadence"], "weekly")
        self.assertNotIn(b"private-details", result.payload)
        self.assertIn({"code": "history_candidate_rejected"}, result.errors)

    def test_playground_seed_only_candidate_never_qualifies_cumulative_feed(self):
        self.write("collect_playground", 'def collect(): raise AssertionError("must require explicit state before collecting")\n')
        result = self.run_adapter("playground")
        self.assertEqual(result.outcome, "prerequisite_missing")
        self.assertFalse(result.evidence["productionBankRestored"])
        self.assertIn({"code": "cumulative_v3_bank_state_required"}, result.errors)

    def test_playground_initialization_and_real_cumulative_cap_preserved(self):
        self.playground_fixture()
        first = self.run_adapter("playground", initialize_state=True)
        self.assertEqual(first.outcome, "collected", first)
        data = json.loads(first.payload)["data"]
        state = data["state"]
        self.assertGreater(data["report"]["reserveAdded"], 0)
        self.assertEqual(data["report"]["automaticAdded"], 0)
        self.assertTrue(first.evidence["freshPublicObservation"])
        self.assertFalse(first.evidence["reviewedSeedCountedAsFresh"])
        second = self.run_adapter("playground", prior_state=state)
        self.assertEqual(second.outcome, "collected", second)
        after = json.loads(second.payload)["data"]
        self.assertEqual(after["state"]["candidate"]["catalog"], state["candidate"]["catalog"])
        self.assertEqual(after["state"]["candidate"]["addedToday"], state["candidate"]["addedToday"])
        self.assertEqual(after["report"]["totalAdded"], 0)
        self.assertEqual(after["report"]["candidateCounts"]["dailyBudget"], 0)
        self.assertEqual(after["report"]["referenceChecks"][0]["state"], "body_checked")
        self.assertEqual(second.evidence["priorStateSha256"], state["stateSha256"])
        self.assertFalse((self.repo / "playground-state").exists())

    def test_playground_missing_search_config_keeps_real_candidate_but_is_not_complete(self):
        self.playground_fixture(configured=False)
        result = self.run_adapter("playground", initialize_state=True)
        self.assertEqual(result.outcome, "prerequisite_missing", result)
        self.assertIn({"code": "naver_search_not_configured"}, result.errors)
        self.assertIn("candidate", json.loads(result.payload)["data"]["state"])
        self.assertFalse(result.completeness)

    def test_playground_unread_reference_is_not_filled_by_old_state(self):
        self.playground_fixture(body_available=False)
        result = self.run_adapter("playground", initialize_state=True)
        self.assertEqual(result.outcome, "incomplete", result)
        self.assertIn({"code": "no_fresh_public_reference_verified"}, result.errors)

    def test_playground_old_music_or_reference_clock_cannot_qualify(self):
        self.playground_fixture()
        self.write("daily_music", MUSIC + '''
original=discover
def discover(now=None):
    value=original(now);value["generatedAt"]="2020-01-01T00:00:00+00:00";return value
''')
        result = self.run_adapter("playground", initialize_state=True)
        self.assertEqual(result.outcome, "failed")
        self.write("daily_music", MUSIC)
        with (self.repo / "scripts/collect_playground.py").open("a") as file:
            file.write('''
original_check=check_reference_bodies
def check_reference_bodies(found,previous,now):
    refs,checks=original_check(found,previous,now)
    checks[0]["checkedAt"]="2020-01-01T00:00:00+00:00"
    return refs,checks
''')
        result = self.run_adapter("playground", initialize_state=True)
        self.assertEqual(result.outcome, "incomplete", result)
        self.assertFalse(result.evidence["freshPublicObservation"])
        self.assertIn({"code": "public_reference_clock_not_fresh"}, result.errors)

    def test_playground_rejects_state_digest_tampering(self):
        self.playground_fixture()
        first = self.run_adapter("playground", initialize_state=True)
        state = json.loads(first.payload)["data"]["state"]
        state["candidate"]["addedToday"] = 0
        rejected = self.run_adapter("playground", prior_state=state)
        self.assertEqual(rejected.outcome, "failed")

    def test_albums_full_collection_reuses_exact_slot_and_bundles_every_asset(self):
        self.albums_fixture()
        capture = self.captures()
        result = self.run_adapter("albums", captured_charts=capture, initialize_state=True)
        self.assertEqual(result.outcome, "collected", result)
        self.assertEqual(result.source_at, self.due)
        state = json.loads(result.payload)["data"]["state"]
        snapshot = state["snapshot"]
        self.assertTrue(snapshot["recordsRefreshed"])
        points = snapshot["tracks"]
        self.assertEqual(points["in-chart"]["charts"]["melon_top100"][-1]["rank"], 1)
        self.assertEqual(points["out-chart"]["charts"]["melon_top100"][-1],
                         {"at": self.due.isoformat(), "trackId": "999", "rank": None, "status": "out"})
        self.assertFalse(result.evidence["independentCapture"])
        self.assertFalse(result.evidence["chartNetworkReadsPerformed"])
        self.assertTrue(result.evidence["allReferencedAssetsBundled"])
        self.assertEqual(len(state["assetBundle"]), 1)
        asset = state["assetBundle"][0]
        self.assertEqual(hashlib.sha256(base64.b64decode(asset["data"])).hexdigest(), asset["sha256"])
        self.assertFalse((self.repo / "albums/asset-cache").exists())
        capture["charts"]["melon_top100"]["sourceAt"] = (self.due - timedelta(hours=1)).isoformat()
        wrong = self.run_adapter("albums", captured_charts=capture, initialize_state=True)
        self.assertEqual(wrong.outcome, "failed")

    def test_albums_requires_explicit_isolated_state(self):
        self.albums_fixture()
        result = self.run_adapter("albums", captured_charts=self.captures())
        self.assertEqual(result.outcome, "prerequisite_missing")
        self.assertIn({"code": "isolated_album_state_required"}, result.errors)

    def test_albums_missing_asset_never_qualifies_full_collection(self):
        self.albums_fixture(asset=False)
        result = self.run_adapter("albums", captured_charts=self.captures(), initialize_state=True)
        self.assertEqual(result.outcome, "incomplete", result)
        self.assertFalse(result.evidence["allReferencedAssetsBundled"])
        self.assertTrue(any(row["code"] == "album_asset_missing_or_unsafe" for row in result.errors))

    def test_albums_round_trip_state_preserves_original_history_clocks(self):
        self.albums_fixture()
        first = self.run_adapter("albums", captured_charts=self.captures(), initialize_state=True)
        state = json.loads(first.payload)["data"]["state"]
        old_hour = (self.due - timedelta(hours=1)).isoformat()
        for kind in a.CHARTS:
            state["snapshot"]["tracks"]["in-chart"]["charts"][kind].append(
                {"at": old_hour, "trackId": "1", "rank": 2, "status": "ranked"})
        state = a._state("albums", snapshot=state["snapshot"], assetBundle=state["assetBundle"])
        second = self.run_adapter("albums", captured_charts=self.captures(), prior_state=state)
        self.assertEqual(second.outcome, "collected", second)
        after = json.loads(second.payload)["data"]["state"]
        history = after["snapshot"]["tracks"]["in-chart"]["charts"]["melon_top100"]
        self.assertEqual([p["at"] for p in history], [old_hour, self.due.isoformat()])
        self.assertEqual(len(after["assetBundle"]), 1)
        self.assertEqual(second.evidence["priorStateSha256"], state["stateSha256"])

    def test_albums_preserved_prior_metadata_does_not_become_fresh_success(self):
        self.albums_fixture()
        first = self.run_adapter("albums", captured_charts=self.captures(), initialize_state=True)
        state = json.loads(first.payload)["data"]["state"]
        with (self.repo / "scripts/collect_album_domestic.py").open("a") as file:
            file.write('''
def collect(data,previous,chart_kinds=None):
    assert chart_kinds==set()
    data["assets"]={}
    for item in data["tracks"].values(): item["melon"]={"state":"unmatched"}
    return data
''')
        second = self.run_adapter("albums", captured_charts=self.captures(), prior_state=state)
        self.assertEqual(second.outcome, "incomplete", second)
        snapshot = json.loads(second.payload)["data"]["state"]["snapshot"]
        current = snapshot["tracks"]["in-chart"]["melon"]
        self.assertEqual(current["checkedAt"], state["snapshot"]["tracks"]["in-chart"]["melon"]["checkedAt"])
        self.assertEqual(current["fetchState"], "error")
        self.assertIn({"code": "album_required_source_incomplete", "source": "melon:in-chart"}, second.errors)

    def test_albums_state_bundle_cannot_target_an_outside_path(self):
        self.albums_fixture()
        first = self.run_adapter("albums", captured_charts=self.captures(), initialize_state=True)
        state = json.loads(first.payload)["data"]["state"]
        sentinel = self.root / "outside-asset"
        state["assetBundle"][0]["path"] = str(sentinel)
        state = a._state("albums", snapshot=state["snapshot"], assetBundle=state["assetBundle"])
        rejected = self.run_adapter("albums", captured_charts=self.captures(), prior_state=state)
        self.assertEqual(rejected.outcome, "failed")
        self.assertFalse(sentinel.exists())

    def test_album_single_chart_is_preserved_but_incomplete(self):
        kind = "melon_top100"
        capture = {"sourceType": "melon_public_full_chart", "checkedAt": datetime.now(timezone.utc).isoformat(),
                   "charts": {kind: {"source": a.CHARTS[kind], "sourceAt": self.due.isoformat(), "responseSha256": "b" * 64,
                                     "rows": [[str(i), i] for i in range(1, 101)]}}}
        result = self.run_adapter("albums", captured_charts=capture)
        self.assertEqual(result.outcome, "prerequisite_missing")
        self.assertIn(kind, json.loads(result.payload)["data"]["charts"])

    def test_naive_due_clock_rejected(self):
        with self.assertRaises(ValueError):
            a.run_adapter("music", self.repo, datetime(2026, 12, 1))


if __name__ == "__main__":
    unittest.main()
