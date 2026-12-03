"""Collection-only adapters for V3's isolated trial.

Existing, reviewed collectors run in a throwaway copy containing an explicit
module/data allowlist. Production writers, Git metadata, account files and
inherited credentials are absent. A Python audit hook limits accidental writes
to that copy; this is an additional guard for trusted collector code, not a
general-purpose hostile-code sandbox. Browser contexts are new and anonymous.

``completeness`` describes the stated collection contract, never publication or
permission to cut over. Source clocks are retained; due_at is intent only.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping
import base64
import hashlib
import importlib.util
import json
import os
import re
import signal
import subprocess
import sys
import tempfile

UTC = timezone.utc
NAMES = frozenset({"albums", "schedule", "music", "catalog", "playground", "history", "production"})
OUTCOMES = frozenset({"collected", "incomplete", "prerequisite_missing", "unsupported", "failed", "timed_out"})
SOURCE_CREDENTIALS = frozenset({"ISEGYE_NAVER_CLIENT_ID", "ISEGYE_NAVER_CLIENT_SECRET", "ISEGYE_YOUTUBE_API_KEY"})
MUSIC_CHANNELS = frozenset({"c1", "c2", "c4", "c12", "c13", "c14", "c15", "c17", "c27"})
CHARTS = {
    "melon_top100": "https://www.melon.com/chart/index.htm",
    "melon_hot100": "https://www.melon.com/chart/hot100/index.htm?chartType=D100",
}
# Only reviewed collection/validation paths. Backfill helpers also contain
# dormant CLI entry points; their writer dependencies are deliberately absent.
SOURCE_MODULES = (
    "album_history_backfill", "album_releases", "backfill_channel_videos", "berriz_feed", "build_playground",
    "cafe_batch", "cafe_batch_cards", "cafe_runtime", "cafe_title", "collect_playground",
    "collect_album_domestic", "collect_album_insights", "collect_album_melon_record",
    "collect_album_peak_dates", "collect_album_peak_fallback", "collect_album_records",
    "daily_albums", "daily_music", "daily_music_listing", "enhance_catalog", "enrich_video_durations",
    "fan_search_public_ui", "monthly_history", "music_public_metadata",
    "music_source_availability", "music_video_sources", "notice_highlights", "notice_policy",
    "official_channel_music", "pack_cafe_window", "playground_bank", "playground_pipeline",
    "rebels_melon_backfill", "refresh_catalog_videos", "refresh_reviewed_cafe", "review_cafe_window",
    "review_fan_cards", "review_fan_series", "schedule_feed", "schedule_health",
    "waktaverse_history", "waktaverse_music",
)
DATA_FILES = (
    "catalog/music.json", "catalog/covers.tsv", "catalog/members.json",
    "catalog/video-sources.json", "catalog/video-sources.tsv", "catalog/waktaverse-history.json",
    "catalog/album-releases.json", "schedule/seed.json", "schedule/approved-notices.json",
    "playground/catalog.json", "playground/seed-v1.json", "playground/reserve.json",
    "playground/editorial.json", "visuals/history.json", "albums/snapshot.json",
    "albums/backfills/rebels-20261116.json", "albums/backfills/catalog-20261116.json",
    "albums/peak-reference/guyso-20261118.json", "albums/peak-reference/guyso-dates-20261118.json",
)
MAX_FILE_BYTES = 12_000_000
MAX_COPY_BYTES = 64_000_000
MAX_RESULT_BYTES = 24_000_000
SCOPES = {
    "albums": "fresh registered album metadata, records and covers, supplied same-hour V3 chart observations, and all referenced asset bytes; no publication",
    "schedule": "current approved public Cafe windows, Parable and Berriz; no authenticated sessions or exhaustive fan history",
    "music": "fresh official-channel music discovery and reviewed historical queue; no music publication or existing-link audit",
    "catalog": "fresh approved-channel metadata; full-history and duration coverage require the official source API",
    "playground": "cumulative isolated candidate bank with fresh public reference checks; explicit initialization or prior V3 state required; no production-bank restore",
    "history": "weekly history candidate from newly collected permitted schedule and music sources; no publication",
    "production": "full-site release requires its separately verified build and publication adapter",
}


def _clock(value: str | datetime) -> datetime:
    result = value if isinstance(value, datetime) else datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.tzinfo is None or result.utcoffset() is None:
        raise ValueError("aware_clock_required")
    return result.astimezone(UTC)


def _encoded(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _error(code: str, source: str | None = None) -> dict[str, str]:
    # Never propagate exception messages, raw headers, URLs with keys or bodies.
    clean = lambda v: v if isinstance(v, str) and re.fullmatch(r"[A-Za-z0-9_.:-]{1,120}", v) else "unclassified"
    return {"code": clean(code), **({"source": clean(source)} if source is not None else {})}


@dataclass(frozen=True)
class AdapterResult:
    name: str
    outcome: str
    payload: bytes
    source_at: datetime | None
    collected_at: datetime
    completeness: bool
    evidence: Mapping[str, Any]
    errors: tuple[Mapping[str, str], ...]

    def __post_init__(self) -> None:
        if self.outcome not in OUTCOMES or type(self.completeness) is not bool:
            raise ValueError("invalid_adapter_result")
        if self.completeness != (self.outcome == "collected"):
            raise ValueError("inconsistent_adapter_completion")
        _clock(self.collected_at)
        if self.source_at is not None:
            _clock(self.source_at)
        if not isinstance(self.payload, bytes) or not isinstance(json.loads(self.payload), dict):
            raise ValueError("invalid_adapter_payload")

    @property
    def complete(self) -> bool:
        return self.completeness


def _result(name: str, outcome: str, due_at: datetime, *, data: Any = None,
            source_at: datetime | None = None, evidence: Mapping[str, Any] | None = None,
            errors: tuple[Mapping[str, str], ...] = ()) -> AdapterResult:
    collected = datetime.now(UTC)
    proof = {"scope": SCOPES.get(name, "unsupported adapter"), **dict(evidence or {}),
             "publicationPerformed": False, "productionCredentialsProvided": False,
             "productionCutoverQualified": False}
    body = {"schemaVersion": 3, "adapter": name, "outcome": outcome,
            "dueAt": due_at.isoformat(), "sourceAt": source_at.isoformat() if source_at else None,
            "collectedAt": collected.isoformat(), "completeness": outcome == "collected",
            "evidence": proof, "errors": list(errors), "data": data}
    raw = _encoded(body)
    if len(raw) > MAX_RESULT_BYTES:
        return _result(name, "failed", due_at, errors=(_error("result_size_limit"),))
    return AdapterResult(name, outcome, raw, source_at, collected, outcome == "collected", proof, errors)


def _copy_source(repo: Path, work: Path) -> str:
    if repo.is_symlink() or not repo.is_dir():
        raise ValueError("invalid_repository_root")
    repo = repo.resolve()
    paths = ["scripts/" + name + ".py" for name in SOURCE_MODULES] + list(DATA_FILES)
    batches = repo / "schedule/cafe-batches"
    if batches.exists():
        if batches.is_symlink():
            raise ValueError("symlink_source")
        paths.extend(str(path.relative_to(repo)) for path in sorted(batches.glob("*.json")))
    assets = repo / "albums/asset-cache"
    if assets.exists():
        if assets.is_symlink():
            raise ValueError("symlink_source")
        paths.extend(str(path.relative_to(repo)) for path in sorted(assets.glob("*.webp"))
                     if re.fullmatch(r"[0-9a-f]{64}\.webp", path.name))
    manifest: dict[str, str] = {}
    total = 0
    for rel in paths:
        source = repo / rel
        if not source.exists():
            # Optional baseline data must not be replaced by operating feeds.
            if rel in DATA_FILES:
                continue
            raise ValueError("collector_module_missing")
        if source.is_symlink() or not source.is_file() or not source.resolve().is_relative_to(repo):
            raise ValueError("unsafe_source_path")
        if any(parent.is_symlink() for parent in source.parents if parent != repo and parent.is_relative_to(repo)):
            raise ValueError("symlink_source_parent")
        if source.stat().st_size > MAX_FILE_BYTES:
            raise ValueError("source_file_limit")
        raw = source.read_bytes()
        total += len(raw)
        if len(raw) > MAX_FILE_BYTES or total > MAX_COPY_BYTES:
            raise ValueError("source_copy_limit")
        target = work / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(raw)
        target.chmod(0o444)
        manifest[rel] = hashlib.sha256(raw).hexdigest()
    # This module's trusted dispatcher, never a command supplied by the caller.
    target = work / "scripts/batch_v3/adapters.py"
    target.parent.mkdir(parents=True, exist_ok=True)
    own = Path(__file__).read_bytes()
    target.write_bytes(own)
    manifest["scripts/batch_v3/adapters.py"] = hashlib.sha256(own).hexdigest()
    return hashlib.sha256(_encoded(manifest)).hexdigest()


def _browser_directory(value: Path | str) -> str:
    """Accept a browser cache, never an executable or an arbitrary source root."""
    path = Path(value)
    if not path.is_absolute() or not path.is_dir() or path == Path(path.anchor):
        raise ValueError("invalid_browser_directory")
    if path.is_symlink() or any(parent.is_symlink() for parent in path.parents):
        raise ValueError("symlink_browser_directory")
    binaries = ("chrome-linux/chrome", "chrome-linux64/chrome", "chrome-linux/headless_shell",
                "chrome-linux64/headless_shell", "chrome-headless-shell-linux64/chrome-headless-shell")
    found = False
    for installation in path.iterdir():
        if not re.fullmatch(r"chromium(?:_headless_shell)?-\d+", installation.name):
            continue
        if installation.is_symlink() or not installation.is_dir():
            raise ValueError("unsafe_browser_installation")
        for relative in binaries:
            binary = installation / relative
            if binary.exists():
                if binary.is_symlink() or any(p.is_symlink() for p in binary.parents):
                    raise ValueError("symlink_browser_binary")
                if binary.is_file() and os.access(binary, os.X_OK):
                    found = True
    if not found:
        raise ValueError("chromium_installation_required")
    return str(path)


def validate_browser_path(value: Path | str) -> str:
    """Public preflight check for the same installed-cache contract as collection."""
    return _browser_directory(value)


validate_browser_directory = validate_browser_path


def _environment(work: Path, credentials: Mapping[str, str] | None,
                 browser_path: Path | str | None = None) -> dict[str, str]:
    credentials = dict(credentials or {})
    if set(credentials) - SOURCE_CREDENTIALS:
        raise ValueError("unapproved_credential_name")
    if any(not isinstance(v, str) or len(v) > 4096 or "\x00" in v for v in credentials.values()):
        raise ValueError("invalid_source_credential")
    browser = {"PLAYWRIGHT_BROWSERS_PATH": validate_browser_path(browser_path)} if browser_path is not None else {}
    return {"PATH": os.defpath, "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8", "TZ": "UTC",
            "TMPDIR": str(work / "tmp"), "PYTHONNOUSERSITE": "1", "PYTHONUTF8": "1",
            "ISEGYE_HISTORY_CADENCE": "weekly", **credentials, **browser}


def _run_process(command: list[str], work: Path, env: Mapping[str, str], timeout: float) -> int | None:
    child_env = {**env, "BATCH_V3_ADAPTER_PARENT_PID": str(os.getpid())}
    process = subprocess.Popen(command, cwd=work, env=child_env, stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               start_new_session=True, close_fds=True)
    try:
        return process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait(timeout=10)
        return None
    finally:
        # A collector exception/normal return must not leave an anonymous
        # browser driver alive after its direct Python child has exited.
        if process.poll() is not None:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


def run_adapter(name: str, repo_root: Path | str, due_at: datetime, *, timeout_seconds: float = 180,
                captured_charts: Mapping[str, Any] | list[Mapping[str, Any]] | None = None,
                source_credentials: Mapping[str, str] | None = None,
                prior_state: Mapping[str, Any] | None = None,
                initialize_state: bool = False,
                browser_path: Path | str | None = None) -> AdapterResult:
    """Run one named collection contract, with no inherited environment/secrets.

    captured_charts accepts the existing capture envelope (``charts``,
    ``checkedAt``, ``sourceType``) or a list of such single-chart envelopes.
    Reused chart evidence is explicitly identified, not independent capture.
    Albums/playground return ``data.state`` for the caller's durable V3 archive.
    Pass it as prior_state next run, or explicitly initialize the isolated state.
    The caller must obtain prior_state from its verified V3 archive; the adapter
    checks its contents and hashes, but cannot attest the caller's provenance.
    browser_path is an explicit installed Playwright cache; no browser executable
    path, inherited environment, or account/browser session can be supplied.
    """
    due = _clock(due_at)
    if name not in NAMES:
        return _result(name, "unsupported", due, errors=(_error("adapter_not_supported"),))
    if name == "production":
        return _result(name, "unsupported", due, errors=(_error("verified_release_adapter_required"),))
    if not isinstance(timeout_seconds, (int, float)) or isinstance(timeout_seconds, bool) or not 0 < timeout_seconds <= 2400:
        raise ValueError("invalid_adapter_timeout")
    started = datetime.now(UTC)
    try:
        if (type(initialize_state) is not bool or
            (prior_state is not None and not isinstance(prior_state, Mapping)) or
            (prior_state is not None and initialize_state) or
            (name not in {"albums", "playground"} and (prior_state is not None or initialize_state))):
            raise ValueError("invalid_adapter_state_input")
        with tempfile.TemporaryDirectory(prefix="isegye-v3-collector-") as directory:
            work = Path(directory)
            (work / "tmp").mkdir()
            env = _environment(work, source_credentials, browser_path)
            manifest = _copy_source(Path(repo_root), work)
            inputs = {"dueAt": due.isoformat(), "capturedCharts": captured_charts,
                      "priorState": prior_state, "initializeState": initialize_state}
            encoded = _encoded(inputs)
            if len(encoded) > MAX_RESULT_BYTES:
                raise ValueError("adapter_input_limit")
            (work / "adapter-input.json").write_bytes(encoded)
            command = [sys.executable, "-I", "-B", str(work / "scripts/batch_v3/adapters.py"), "--isolated-child", name]
            exit_code = _run_process(command, work, env, float(timeout_seconds))
            evidence = {"collectorCodeSha256": manifest, "isolatedWorkspace": True,
                        "sourceClockBasis": "actual collection timestamp; item publication timestamps remain separate",
                        "processExitCode": exit_code}
            if exit_code is None:
                return _result(name, "timed_out", due, evidence=evidence, errors=(_error("collector_deadline_exceeded"),))
            path = work / "adapter-result.json"
            if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_RESULT_BYTES:
                return _result(name, "failed", due, evidence=evidence, errors=(_error("collector_result_missing_or_oversized"),))
            value = json.loads(path.read_bytes())
            if not isinstance(value, dict) or value.get("name") != name or value.get("outcome") not in OUTCOMES:
                raise ValueError("invalid_collector_envelope")
            outcome = value["outcome"]
            if exit_code != 0 and outcome == "collected":
                outcome = "failed"
            source = _clock(value["sourceAt"]) if value.get("sourceAt") else None
            now = datetime.now(UTC)
            if source and (source > now or (name != "albums" and source < started)):
                raise ValueError("collector_clock_not_fresh")
            if outcome == "collected" and (not source or value.get("completeness") is not True):
                raise ValueError("completion_without_evidence")
            safe_errors = tuple(_error(row.get("code"), row.get("source")) for row in value.get("errors", []) if isinstance(row, dict))
            if outcome == "failed" and not safe_errors:
                safe_errors = (_error("collector_failed"),)
            return _result(name, outcome, due, data=value.get("data"), source_at=source,
                           evidence={**evidence, **value.get("evidence", {})}, errors=safe_errors)
    except (ValueError, OSError, TypeError, KeyError, json.JSONDecodeError) as exc:
        return _result(name, "failed", due, errors=(_error("adapter_setup_or_result_invalid"), _error(type(exc).__name__)))


def _write_guard(work: Path) -> None:
    """Guard trusted Python collector accidents; publishers are not copied."""
    root = work.resolve()
    sys.dont_write_bytecode = True

    def allowed(path: Any) -> bool:
        if isinstance(path, int):
            return True
        try:
            return Path(os.fsdecode(path)).resolve().is_relative_to(root)
        except (TypeError, ValueError, OSError):
            return False

    def audit(event: str, args: tuple[Any, ...]) -> None:
        if event == "open":
            path, mode, flags = args
            writes = (isinstance(mode, str) and any(c in mode for c in "wax+")) or (isinstance(flags, int) and flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND))
            if writes and not allowed(path):
                raise PermissionError("isolated_collector_write_denied")
        elif event in {"os.remove", "os.rmdir", "os.mkdir", "os.chmod", "os.truncate"}:
            if not allowed(args[0]):
                raise PermissionError("isolated_collector_write_denied")
        elif event in {"os.rename", "os.replace"}:
            if not allowed(args[0]) or not allowed(args[1]):
                raise PermissionError("isolated_collector_write_denied")
        elif event in {"os.symlink", "os.link", "os.system", "os.exec", "os.posix_spawn"}:
            raise PermissionError("isolated_collector_operation_denied")
        elif event == "subprocess.Popen":
            executable = Path(os.fsdecode(args[0])).resolve()
            spec = importlib.util.find_spec("playwright")
            permitted = Path(spec.origin).parent / "driver/node" if spec and spec.origin else None
            if permitted is None or executable != permitted.resolve():
                raise PermissionError("isolated_collector_subprocess_denied")

    sys.addaudithook(audit)


def _music_health(value: Mapping[str, Any]) -> tuple[bool, list[dict[str, str]]]:
    sources = value.get("sources", {})
    errors = []
    if not isinstance(sources, dict) or set(sources) != MUSIC_CHANNELS:
        return False, [_error("music_source_inventory_incomplete")]
    for key, row in sources.items():
        if row.get("state") != "ok" or row.get("verificationErrors", 0) or row.get("historical", {}).get("errors"):
            errors.append(_error("music_source_incomplete", key))
    return not errors, errors


def _fresh_schedule() -> tuple[dict[str, Any], dict[str, Any]]:
    import refresh_reviewed_cafe
    import schedule_feed
    import schedule_health
    packet = refresh_reviewed_cafe.run()
    value = schedule_feed.collect(cafe_review=packet, now=datetime.now(UTC).isoformat())
    schedule_feed.validate(value)
    return value, schedule_health.assess(value, now=value["generatedAt"])


def _state(name: str, **value: Any) -> dict[str, Any]:
    value = {"schemaVersion": 3, "adapter": name, **value}
    return {**value, "stateSha256": hashlib.sha256(_encoded(value)).hexdigest()}


def _verified_state(value: Mapping[str, Any], name: str) -> dict[str, Any]:
    raw = dict(value)
    digest = raw.pop("stateSha256", None)
    if (raw.get("schemaVersion") != 3 or raw.get("adapter") != name or
        digest != hashlib.sha256(_encoded(raw)).hexdigest()):
        raise ValueError("invalid_prior_state")
    return raw


def _validated_album_charts(inputs: Mapping[str, Any]) -> dict[str, Any]:
    supplied = inputs.get("capturedCharts")
    if not supplied:
        return {}
    envelopes = supplied if isinstance(supplied, list) else [supplied]
    due = _clock(inputs["dueAt"])
    now = datetime.now(UTC)
    charts = {}
    for envelope in envelopes:
        if not isinstance(envelope, dict) or envelope.get("sourceType") != "melon_public_full_chart":
            raise ValueError("invalid_capture_identity")
        observed = _clock(envelope["checkedAt"])
        if observed > now or observed < due:
            raise ValueError("invalid_capture_clock")
        for kind, chart in envelope.get("charts", {}).items():
            if kind not in CHARTS or kind in charts or chart.get("source") != CHARTS[kind] or _clock(chart["sourceAt"]) != due:
                raise ValueError("capture_source_slot_mismatch")
            rows = chart["rows"]
            if (not isinstance(rows, list) or len(rows) != 100 or
                any(not isinstance(row, list) or len(row) != 2 or not isinstance(row[0], str) or
                    not re.fullmatch(r"\d+", row[0]) or type(row[1]) is not int for row in rows) or
                len({row[0] for row in rows}) != 100 or {row[1] for row in rows} != set(range(1, 101)) or
                not re.fullmatch(r"[0-9a-f]{64}", chart.get("responseSha256", ""))):
                raise ValueError("invalid_capture_rows")
            charts[kind] = {**chart, "captureCheckedAt": observed.isoformat()}
    return charts


def _restore_album_assets(entries: list[Mapping[str, Any]]) -> None:
    if not isinstance(entries, list) or len(entries) > 1500:
        raise ValueError("invalid_album_asset_bundle")
    seen = set()
    total = 0
    for row in entries:
        sha = row.get("sha256", "")
        if (not re.fullmatch(r"[0-9a-f]{64}", sha) or sha in seen or
            row.get("path") != "albums/asset-cache/" + sha + ".webp" or row.get("encoding") != "base64"):
            raise ValueError("invalid_album_asset_bundle_entry")
        raw = base64.b64decode(row["data"], validate=True)
        total += len(raw)
        if (len(raw) > MAX_FILE_BYTES or total > MAX_COPY_BYTES or row.get("bytes") != len(raw) or
            hashlib.sha256(raw).hexdigest() != sha or raw[:4] != b"RIFF" or raw[8:12] != b"WEBP"):
            raise ValueError("invalid_album_asset_bytes")
        path = Path(row["path"])
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
        seen.add(sha)


def _album_asset_bundle(snapshot: Mapping[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    import daily_albums
    bundle, errors = [], []
    total = 0
    entries = daily_albums.asset_entries(snapshot)
    for sid, track in snapshot["tracks"].items():
        for field in ("artwork", "melonHonor"):
            asset = track.get(field, {}).get("asset")
            if asset is not None and asset not in entries:
                errors.append(_error("album_asset_reference_missing", sid))
    for sha, row in sorted(entries.items()):
        path = Path(row["path"])
        if (path.is_symlink() or not path.is_file() or
            not path.resolve().is_relative_to(Path.cwd().resolve()) or path.stat().st_size > MAX_FILE_BYTES):
            errors.append(_error("album_asset_missing_or_unsafe", sha))
            continue
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != sha or raw[:4] != b"RIFF" or raw[8:12] != b"WEBP":
            errors.append(_error("album_asset_hash_or_format_invalid", sha))
            continue
        total += len(raw)
        if total > MAX_COPY_BYTES:
            raise ValueError("album_asset_bundle_limit")
        bundle.append({"path": row["path"], "sha256": sha, "encoding": "base64",
                       "bytes": len(raw), "data": base64.b64encode(raw).decode("ascii")})
    return bundle, errors


def _collect_albums(inputs: Mapping[str, Any]) -> dict[str, Any]:
    charts = _validated_album_charts(inputs)
    due = _clock(inputs["dueAt"])
    if set(charts) != set(CHARTS):
        return {"outcome": "prerequisite_missing", "data": {"charts": charts},
                "errors": [_error("v3_same_slot_chart_pair_incomplete")]}
    import daily_albums
    import collect_album_domestic as domestic
    supplied = inputs.get("priorState")
    if supplied is not None:
        state = _verified_state(supplied, "albums")
        previous = daily_albums.validate(state["snapshot"])
        _restore_album_assets(state["assetBundle"])
        origin = "supplied_v3_state"
    elif inputs.get("initializeState"):
        previous = {"schemaVersion": 1, "generatedAt": datetime.now(UTC).isoformat(),
                    "tracks": {}, "providers": {}, "assets": {}}
        origin = "explicit_empty_v3_initialization"
    else:
        return {"outcome": "prerequisite_missing", "sourceAt": due.isoformat(),
                "data": {"charts": charts}, "errors": [_error("isolated_album_state_required")]}

    def with_archived_charts(data: dict[str, Any], old: dict[str, Any], chart_kinds: Any = None) -> dict[str, Any]:
        # Keep all reviewed metadata/artwork reads while suppressing *every*
        # chart GET. Only the caller's exact-slot, full-100 captures supply rank.
        data = domestic.collect(data, old, chart_kinds=set())
        now = datetime.now(UTC)
        for kind, chart in charts.items():
            ranks = dict(chart["rows"])
            data.setdefault("domesticCharts", {})[kind] = {
                "state": "ok", "checkedAt": chart["captureCheckedAt"], "updatedAt": chart["sourceAt"],
                "source": chart["source"], "limit": 100, "sourceType": "public_chart",
                "captureOrigin": "v3_same_slot_archive", "responseSha256": chart["responseSha256"]}
            for sid, item in data["tracks"].items():
                track = item.get("melon", {}).get("trackId")
                if not track:
                    continue
                point = {"at": chart["sourceAt"], "trackId": track, "rank": ranks.get(track),
                         "status": "ranked" if track in ranks else "out"}
                prior = old.get("tracks", {}).get(sid, {}).get("charts", {}).get(kind, [])
                history = domestic.merge(prior, point, now, track, 100)
                item.setdefault("charts", {})[kind] = history
                item["melon"][kind.replace("melon_", "") + "History"] = history
        return data

    daily_albums.domestic_collect = with_archived_charts
    value = daily_albums.collect(previous)
    daily_albums.validate(value, exact=True, fresh=True)
    health = daily_albums.health(value)
    bundle, errors = _album_asset_bundle(value)
    errors += [_error("album_required_source_incomplete", item) for item in health["incompleteRequired"]]
    # The original collector intentionally keeps optional provider failures as
    # warnings; retain that explicit contract without claiming exhaustive data.
    reports = {}
    for group in ("albums-domestic", "albums-records"):
        path = Path("test-results") / group / "report.json"
        if path.is_file() and path.stat().st_size <= MAX_FILE_BYTES:
            reports[group] = json.loads(path.read_bytes())
    state = _state("albums", snapshot=value, assetBundle=bundle)
    return {"outcome": "collected" if not errors else "incomplete", "sourceAt": due.isoformat(),
            "completeness": not errors, "data": {"state": state, "health": health,
                "chartCaptures": charts, "collectionReports": reports}, "errors": errors,
            "evidence": {"sourceClockBasis": "original supplied V3 chart source hour; metadata keeps its own actual collection clock",
                "independentCapture": False, "chartNetworkReadsPerformed": False,
                "metadataRefreshPerformed": True, "recordsRefreshPerformed": True,
                "stateOrigin": origin, "priorStateSha256": supplied.get("stateSha256") if supplied else None,
                "allReferencedAssetsBundled": not any(row["code"].startswith("album_asset_") for row in errors),
                "bundledAssets": len(bundle), "cumulativeProductionMergePerformed": False}}


def _reference_state(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict) or len(value) > 200 or len(_encoded(value)) > 2_000_000:
        raise ValueError("invalid_reference_state")
    for ident, row in value.items():
        if (not re.fullmatch(r"\d{1,12}", ident) or not isinstance(row, dict) or
            row.get("url") != "https://cafe.naver.com/steamindiegame/" + ident or
            row.get("state") != "body_checked" or
            not re.fullmatch(r"[0-9a-f]{64}", row.get("bodySha256", "")) or
            _clock(row["checkedAt"]) > datetime.now(UTC)):
            raise ValueError("invalid_reference_evidence")
    return value


def _collect_playground(inputs: Mapping[str, Any]) -> dict[str, Any]:
    import collect_playground
    import daily_music
    import playground_bank as bank
    supplied = inputs.get("priorState")
    previous, references = None, {}
    if supplied is not None:
        state = _verified_state(supplied, "playground")
        previous = bank.validate_stored_feed(state["candidate"])
        references = _reference_state(state["references"])
        if (_clock(previous["generatedAt"]) > datetime.now(UTC) or
            type(previous.get("addedToday")) is not int or not 0 <= previous["addedToday"] <= bank.MAX_DAILY or
            previous.get("batchDate") != _clock(previous["generatedAt"]).astimezone(bank.KST).date().isoformat()):
            raise ValueError("invalid_cumulative_bank_clock_or_budget")
        origin = "supplied_v3_state"
    elif inputs.get("initializeState"):
        origin = "explicit_reviewed_seed_initialization"
    else:
        return {"outcome": "prerequisite_missing", "errors": [_error("cumulative_v3_bank_state_required")],
                "evidence": {"productionBankRestored": False}}
    work = Path("playground-state")
    work.mkdir(exist_ok=True)
    if previous is not None:
        (work / "previous.json").write_bytes(_encoded(previous))
    (work / "references-before.json").write_bytes(_encoded(references))
    # Supply a new discovery result, never a copied operating music feed. The
    # reviewed catalog remains an explicitly retained baseline of candidate IDs.
    music_started = datetime.now(UTC)
    music = daily_music.discover()
    daily_music.validate(music["rows"])
    if not music_started <= _clock(music["generatedAt"]) <= datetime.now(UTC):
        raise ValueError("playground_music_discovery_clock_not_fresh")
    _, errors = _music_health(music)
    (work / "music.json").write_bytes(_encoded({**music, "feed": "daily-music"}))
    exit_code = collect_playground.collect()
    report = json.loads(Path("playground-discovery.json").read_bytes())
    candidate = json.loads((work / "candidate.json").read_bytes())
    bank.validate_stored_feed(candidate)
    references = _reference_state(json.loads((work / "references.json").read_bytes()))
    # The existing collector skips reads after its addition cap. A V3 retry
    # still checks public references, while preserving the zero-addition cap.
    if report.get("candidateCounts", {}).get("dailyBudget") == 0:
        found, warnings = collect_playground.discover_references()
        references, checks = collect_playground.check_reference_bodies(found, references, _clock(report["generatedAt"]))
        references = _reference_state(references)
        report.update(referenceWarnings=warnings, referenceChecks=checks)
    before = {row["id"]: row for row in previous["catalog"]["questions"]} if previous else {}
    after = {row["id"]: row for row in candidate["catalog"]["questions"]}
    used = previous["addedToday"] if previous and previous["batchDate"] == candidate["batchDate"] else 0
    if (any(after.get(key) != row for key, row in before.items()) or
        candidate["generatedAt"] != report["generatedAt"] or
        report.get("previousSha256") != (previous["sha256"] if previous else None) or
        type(report.get("totalAdded")) is not int or report["totalAdded"] < 0 or
        type(candidate.get("addedToday")) is not int or
        candidate["addedToday"] != used + report["totalAdded"] or
        not 0 <= candidate["addedToday"] <= bank.MAX_DAILY):
        raise ValueError("cumulative_bank_invariant_failed")
    if previous and len(after.keys() - before.keys()) != report["totalAdded"] + report.get("reviewedAdded", 0):
        raise ValueError("cumulative_bank_additions_mismatch")
    for check in report.get("sourceChecks", []):
        if check.get("state") == "deferred":
            errors.append(_error("playground_source_deferred"))
    for warning in report.get("referenceWarnings", []):
        errors.append(_error(warning))
    for check in report.get("referenceChecks", []):
        if check.get("state") != "body_checked":
            errors.append(_error("public_reference_not_checked"))
        elif not music_started <= _clock(check["checkedAt"]) <= datetime.now(UTC):
            errors.append(_error("public_reference_clock_not_fresh"))
    fresh = any(row.get("state") == "body_checked" and music_started <= _clock(row["checkedAt"]) <= datetime.now(UTC)
                for row in report.get("referenceChecks", []))
    if not fresh:
        errors.append(_error("no_fresh_public_reference_verified"))
    if exit_code or report.get("status") != "checked":
        errors.append(_error("playground_collection_failed"))
    state = _state("playground", candidate=candidate, references=references)
    missing_config = any(row["code"] == "naver_search_not_configured" for row in errors)
    return {"data": {"state": state, "report": report, "musicDiscovery": music},
            "sourceAt": report["generatedAt"], "completeness": not errors,
            "outcome": "collected" if not errors else "prerequisite_missing" if missing_config else "incomplete",
            "errors": errors, "evidence": {"candidateStateOrigin": origin,
                "priorStateSha256": supplied.get("stateSha256") if supplied else None,
                "freshPublicObservation": fresh, "freshMusicDiscoveryPerformed": True,
                "cumulativeStateValidated": True, "dailyAdditionCap": bank.MAX_DAILY,
                "productionBankRestored": False, "reviewedSeedCountedAsFresh": False}}


def _child_collect(name: str, inputs: Mapping[str, Any]) -> dict[str, Any]:
    if name == "albums":
        return _collect_albums(inputs)
    if name == "music":
        import daily_music
        value = daily_music.discover()
        daily_music.validate(value["rows"])
        complete, errors = _music_health(value)
        return {"data": value, "sourceAt": value["generatedAt"], "completeness": complete,
                "outcome": "collected" if complete else "incomplete", "errors": errors,
                "evidence": {"requiredSources": len(MUSIC_CHANNELS), "liveDiscovery": True,
                             "existingLinkAuditPerformed": False}}
    if name == "catalog":
        import refresh_catalog_videos as catalog
        value = catalog.collect({})  # Never relabel a repository/V1 cache as fresh.
        errors = [_error("channel_not_refreshed", row["key"]) for row in value["channels"] if row.get("status") != "ok"]
        key = os.environ.pop("ISEGYE_YOUTUBE_API_KEY", "")
        durations = None
        backfill = []
        if key:
            import backfill_channel_videos
            import enrich_video_durations
            try:
                value, backfill = backfill_channel_videos.backfill(value, key)
                durations, _ = enrich_video_durations.collect(value, {}, key)
            except Exception as exc:
                errors.append(_error("official_api_collection_failed"))
                errors.append(_error(type(exc).__name__))
        else:
            errors.append(_error("youtube_api_key_required_for_full_contract"))
        expected = {row["key"]: row["channelId"] for row in catalog.channels()}
        actual = {row.get("key"): row.get("channelId") for row in value["channels"]}
        if len(value["channels"]) != 22 or actual != expected:
            errors.append(_error("channel_inventory_incomplete"))
        full = all(row.get("coverageComplete") is True for row in value["channels"])
        ids = {video["id"] for row in value["channels"] for video in row["videos"]}
        duration_complete = durations is not None and ids <= set(durations.get("seconds", {}))
        if key and (not full or not duration_complete):
            errors.append(_error("catalog_history_or_durations_incomplete"))
        return {"data": {"catalog": value, "durations": durations, "backfill": backfill},
                "sourceAt": value["checkedAt"], "completeness": not errors,
                "outcome": "collected" if not errors else "incomplete" if key else "prerequisite_missing",
                "errors": errors, "evidence": {"freshChannels": sum(row.get("status") == "ok" for row in value["channels"]),
                    "fullHistoryComplete": full, "durationCoverageComplete": duration_complete,
                    "repositoryCatalogReplayed": False}}
    if name in {"schedule", "history"}:
        schedule, health = _fresh_schedule()
        errors = [_error("schedule_source_incomplete", source) for source in health["incompleteSources"]]
        if name == "schedule":
            return {"data": {"snapshot": schedule, "health": health}, "sourceAt": schedule["generatedAt"],
                    "completeness": not errors, "outcome": "collected" if not errors else "incomplete",
                    "errors": errors, "evidence": {"requiredSources": list(health["sources"]), "publicReviewPerformed": True}}
        import daily_music
        import monthly_history
        music = daily_music.discover(now=_clock(schedule["generatedAt"]))
        complete, music_errors = _music_health(music)
        errors += music_errors
        fresh = {"generatedAt": schedule["generatedAt"], "cadence": "weekly", "schedule": schedule, "music": music}
        try:
            value = monthly_history.combine_inputs(fresh)
            monthly_history.validate(value)
        except (ValueError, TypeError, KeyError) as exc:
            # Preserve the successfully collected inputs even if composition is
            # rejected. They do not authorize publication or a fabricated result.
            return {"data": {"inputs": fresh, "scheduleHealth": health},
                    "sourceAt": fresh["generatedAt"], "completeness": False,
                    "outcome": "incomplete", "errors": [*errors, _error("history_candidate_rejected"), _error(type(exc).__name__)],
                    "evidence": {"cadence": "weekly", "freshSourceInputs": True,
                                 "cumulativeProductionMergePerformed": False}}
        return {"data": {"snapshot": value, "inputs": fresh, "scheduleHealth": health},
                "sourceAt": value["generatedAt"], "completeness": not errors and complete,
                "outcome": "collected" if not errors and complete else "incomplete", "errors": errors,
                "evidence": {"cadence": "weekly", "through": value["through"], "freshSourceInputs": True,
                             "cumulativeProductionMergePerformed": False}}
    if name == "playground":
        return _collect_playground(inputs)
    return {"outcome": "unsupported", "errors": [_error("adapter_not_supported")]}


def _parent_death_guard(expected_parent: int) -> None:
    """Linux collector owns its session; parent loss terminates its whole tree.

    Configure after exec (no unsafe preexec_fn in a possibly threaded caller),
    then verify the parent PID to cover death before prctl was installed.
    """
    if sys.platform != "linux" or expected_parent <= 1 or os.getpgrp() != os.getpid():
        raise RuntimeError("linux_owned_collector_session_required")

    def terminate_group(signum: int, _frame: Any) -> None:
        try:
            os.killpg(os.getpid(), signal.SIGKILL)
        finally:
            os._exit(128 + signum)

    signal.signal(signal.SIGTERM, terminate_group)
    import ctypes
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(1, int(signal.SIGTERM), 0, 0, 0) != 0:  # PR_SET_PDEATHSIG
        raise OSError(ctypes.get_errno(), "parent_death_guard_unavailable")
    if os.getppid() != expected_parent:
        terminate_group(signal.SIGTERM, None)


def _child_main(name: str) -> int:
    work = Path.cwd().resolve()
    if name not in NAMES or name == "production":
        return 2
    _parent_death_guard(int(os.environ.get("BATCH_V3_ADAPTER_PARENT_PID", "0")))
    sys.path.insert(0, str(work / "scripts"))
    _write_guard(work)
    try:
        inputs = json.loads((work / "adapter-input.json").read_bytes())
        _clock(inputs["dueAt"])
        result = _child_collect(name, inputs)
    except (ModuleNotFoundError, ImportError) as exc:
        result = {"outcome": "prerequisite_missing", "errors": [_error("collector_dependency_missing"), _error(type(exc).__name__)]}
    except Exception as exc:
        result = {"outcome": "failed", "errors": [_error("collector_execution_failed"), _error(type(exc).__name__)]}
    result.update(name=name)
    result.setdefault("evidence", {})["parentDeathGuard"] = "linux_pdeathsig_owned_process_group"
    result.setdefault("completeness", result["outcome"] == "collected")
    (work / "adapter-result.json").write_bytes(_encoded(result))
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] != "--isolated-child":
        raise SystemExit("Use run_adapter with an allowlisted collection target")
    raise SystemExit(_child_main(sys.argv[2]))
