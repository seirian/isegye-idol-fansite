"""Immutable trial configuration, separate from main-branch workflow manifests."""
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta
from pathlib import Path
import hashlib
import json
import re

UTC = timezone.utc
KST = timezone(timedelta(hours=9))
NAMESPACE = re.compile(r"trial-[a-z0-9][a-z0-9-]{2,70}\Z")


def stamp(value):
    out = datetime.fromisoformat(value.replace("Z", "+00:00")) if isinstance(value, str) else value
    if not isinstance(out, datetime) or out.tzinfo is None:
        raise ValueError("An explicit timezone is required")
    return out.astimezone(UTC)


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False, default=lambda obj: obj.isoformat()).encode()


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def safe_root(value):
    path = Path(value).expanduser().absolute()
    for item in (path, *path.parents):
        if item.is_symlink():
            raise ValueError("State paths must not contain symlinks")
    path = path.resolve()
    if path == Path("/") or any(str(path) == p or str(path).startswith(p + "/")
                               for p in ("/web", "/var/www", "/etc", "/proc", "/sys", "/dev")):
        raise ValueError("Trial state must be outside production and system paths")
    return path


def runtime_digest(root):
    """Pin executable material; data-only commits do not hide code changes."""
    root = Path(root)
    paths = sorted((root / "scripts").rglob("*.py"))
    paths += [root / "scripts/batch_v3/schema.sql", root / "deploy/batch-v3/requirements.txt"]
    return digest({str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
                   for p in paths if p.is_file()})


@dataclass(frozen=True)
class BatchSpec:
    name: str
    scope: str
    cadence: str
    hour: int = 0
    minute: int = 0
    weekday: int = 6
    grace_seconds: int = 300
    deadline_seconds: int = 3540
    night_pause: bool = False
    required: bool = True

    def __post_init__(self):
        if any(type(getattr(self, name)) is not int for name in (
                "hour", "minute", "weekday", "grace_seconds", "deadline_seconds")):
            raise ValueError("Schedule fields must be integers")
        if type(self.night_pause) is not bool or type(self.required) is not bool:
            raise ValueError("Policy flags must be booleans")
        if self.cadence not in ("hourly", "two_hourly", "daily", "weekly"):
            raise ValueError("Unknown cadence")
        if not re.fullmatch(r"[a-z][a-z0-9_]{1,50}", self.name + ""):
            raise ValueError("Invalid batch name")
        if not re.fullmatch(r"[a-z][a-z0-9_]{1,50}", self.scope + ""):
            raise ValueError("Invalid batch scope")
        if not (0 <= self.hour < 24 and 0 <= self.minute < 60 and 0 <= self.weekday < 7):
            raise ValueError("Invalid local schedule")
        if not (0 <= self.grace_seconds < self.deadline_seconds <= 86400):
            raise ValueError("Invalid source deadline")
        if self.name == "melon" and (self.cadence != "hourly" or not self.night_pause
                                     or self.scope not in ("melon_top100", "melon_hot100")
                                     or self.minute != 0 or self.deadline_seconds >= 3600):
            raise ValueError("Melon requires the preserved hourly source-clock and night-pause contract")


@dataclass(frozen=True)
class Config:
    namespace: str
    start_at: datetime
    end_at: datetime
    batches: tuple
    _serialized_document: bytes

    @property
    def document(self):
        return json.loads(self._serialized_document)

    @classmethod
    def load(cls, path):
        def no_duplicates(pairs):
            value = {}
            for key, item in pairs:
                if key in value:
                    raise ValueError("Duplicate JSON configuration key")
                value[key] = item
            return value
        raw = Path(path).read_bytes()
        if len(raw) > 128_000:
            raise ValueError("Oversize configuration")
        return cls.from_dict(json.loads(raw, object_pairs_hook=no_duplicates))

    @classmethod
    def from_dict(cls, doc):
        if type(doc.get("schemaVersion")) is not int or doc.get("schemaVersion") != 3 or doc.get("mode") != "shadow":
            raise ValueError("Only the isolated V3 shadow trial is enabled")
        if not NAMESPACE.fullmatch(doc.get("namespace", "")):
            raise ValueError("A dedicated trial namespace is required")
        start, end = stamp(doc["startAt"]), stamp(doc["endAt"])
        if end - start != timedelta(hours=72):
            raise ValueError("The initial evaluation window is exactly 72 hours")
        if start.minute or start.second or start.microsecond:
            raise ValueError("Declare T0 on an exact hour before activation")
        if doc.get("timezone") != "Asia/Seoul":
            raise ValueError("The reviewed schedule is Asia/Seoul")
        batches = tuple(BatchSpec(**item) for item in doc["batches"])
        if not batches or len(batches) > 16:
            raise ValueError("Invalid batch count")
        keys = [(b.name, b.scope) for b in batches]
        if len(keys) != len(set(keys)):
            raise ValueError("Duplicate batch scope")
        if (type(doc.get("maxAttempts", 3)) is not int or type(doc.get("retrySeconds", 900)) is not int
                or doc.get("maxAttempts", 3) != 3 or doc.get("retrySeconds", 900) != 900):
            raise ValueError("Preserve the reviewed bounded retry policy")
        return cls(doc["namespace"], start, end, batches, canonical(doc))

    @property
    def sha256(self):
        return digest(self.document)


def example(start_at):
    """An explicit initial scope. Unimplemented production publication is never inferred."""
    start_at = stamp(start_at)
    return {"schemaVersion": 3, "mode": "shadow", "namespace": "trial-v3-" + start_at.strftime("%Y%m%d%H"),
            "timezone": "Asia/Seoul", "startAt": start_at.isoformat(),
            "endAt": (start_at + timedelta(hours=72)).isoformat(),
            "maxAttempts": 3, "retrySeconds": 900,
            "batches": [
                {"name": "melon", "scope": kind, "cadence": "hourly", "night_pause": True}
                for kind in ("melon_top100", "melon_hot100")],
            "cutoverTargets": ["melon", "albums", "schedule", "music", "catalog", "playground", "history", "production"],
            "productionPublisherQualified": False}
