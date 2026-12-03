"""Fenced publication into an owned, isolated local filesystem only.

This adapter qualifies a shadow destination, never the production SFTP host.
All cooperating writers serialize on the destination lock. Activation also holds
the authoritative PostgreSQL publication guard; network I/O is forbidden there.
"""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
import fcntl
import hashlib
import json
import os
import re
import stat
import tempfile
import time

from .archive import MAX_OBJECT_BYTES, atomic_write, fsync_dir
from .config import NAMESPACE, canonical, safe_root, stamp

UTC = timezone.utc
HEX = re.compile(r"[0-9a-f]{64}\Z")
NAME = re.compile(r"[a-z][a-z0-9_]{1,50}\Z")
OWNER = b"isegye-batch-v3-isolated-publisher:v1\n"
META_LIMIT = 16_384


class PublishRejected(ValueError):
    """A deterministic rejection before any new activation."""

    def __init__(self, code):
        self.code = code
        super().__init__(code)


class PublicationCorrupt(ValueError):
    """Stored evidence is inconsistent: do not infer success or retry a write."""


def _now():
    return datetime.now(UTC)


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _hex(value):
    return isinstance(value, str) and HEX.fullmatch(value) is not None


def _command_id(namespace, job_id, checksum):
    return _sha((namespace + "|" + job_id + "|" + checksum).encode())


def _seal(document):
    return canonical({**document, "metadata_sha256": _sha(canonical(document))})


def _read(path, limit):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise PublicationCorrupt("unreadable_or_linked_evidence") from exc
    with os.fdopen(fd, "rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            raise PublicationCorrupt("invalid_evidence_file")
        raw = handle.read(limit + 1)
    if len(raw) > limit:
        raise PublicationCorrupt("oversized_evidence")
    return raw


def _document(path):
    raw = _read(path, META_LIMIT)
    if raw is None:
        return None
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise PublicationCorrupt("duplicate_evidence_key")
            result[key] = value
        return result
    try:
        doc = json.loads(raw, object_pairs_hook=unique)
        if not isinstance(doc, dict):
            raise ValueError()
        claimed = doc.pop("metadata_sha256")
        if not _hex(claimed) or claimed != _sha(canonical(doc)):
            raise ValueError()
        return doc
    except (ValueError, KeyError, TypeError) as exc:
        raise PublicationCorrupt("invalid_evidence_document") from exc


def _immutable(path, raw):
    """Publish complete bytes once; an interrupted temp file is never evidence."""
    path = Path(path)
    fd, temporary = tempfile.mkstemp(prefix=".pending-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.link(temporary, path)
            fsync_dir(path.parent)
        except FileExistsError:
            if _read(path, max(META_LIMIT, len(raw))) != raw:
                raise PublicationCorrupt("immutable_evidence_conflict")
    finally:
        os.unlink(temporary)
    if _read(path, max(META_LIMIT, len(raw))) != raw:
        raise PublicationCorrupt("immutable_evidence_readback_differs")


class FsPublisher:
    def __init__(self, root):
        self.root = safe_root(root)
        if self.root.exists() and not self.root.is_dir():
            raise PublishRejected("publisher_root_not_directory")
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        owner = self.root / ".owner"
        if not owner.exists() and any(self.root.iterdir()):
            raise PublishRejected("publisher_root_not_owned")
        _immutable(owner, OWNER)
        fsync_dir(self.root.parent)

    def _path(self, relative):
        path = self.root / relative
        if not path.resolve().is_relative_to(self.root):
            raise PublicationCorrupt("publisher_path_escaped")
        for item in (path, *path.parents):
            if item == self.root.parent:
                break
            if item.is_symlink():
                raise PublicationCorrupt("publisher_symlink")
        return path

    def _target(self, namespace, target, create=False):
        if not isinstance(namespace, str) or not NAMESPACE.fullmatch(namespace):
            raise PublishRejected("invalid_trial_namespace")
        parts = target.split("--") if isinstance(target, str) else []
        if len(parts) != 2 or not all(NAME.fullmatch(part) for part in parts):
            raise PublishRejected("invalid_publication_target")
        if _read(self._path(".owner"), META_LIMIT) != OWNER:
            raise PublicationCorrupt("publisher_owner_changed")
        directory = self._path(namespace + "/" + target)
        if not directory.exists():
            if not create:
                return None
            directory.mkdir(parents=True, mode=0o700, exist_ok=True)
            fsync_dir(directory.parent)
            fsync_dir(self.root)
        if not directory.is_dir():
            raise PublicationCorrupt("publisher_target_not_directory")
        owner = directory / ".owner"
        expected = canonical({"namespace": namespace, "target": target, "kind": "isolated_publisher"})
        if not owner.exists() and any(directory.iterdir()):
            raise PublicationCorrupt("publisher_target_not_owned")
        if create:
            _immutable(owner, expected)
            for name in ("objects", "commands", "receipts"):
                path = self._path(namespace + "/" + target + "/" + name)
                path.mkdir(mode=0o700, exist_ok=True)
                if not path.is_dir():
                    raise PublicationCorrupt("publisher_storage_not_directory")
            fsync_dir(directory)
        elif _read(owner, META_LIMIT) != expected:
            raise PublicationCorrupt("publisher_target_owner_changed")
        return directory

    @contextmanager
    def _locked(self, directory):
        path = self._path(str((directory / ".publish.lock").relative_to(self.root)))
        fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise PublicationCorrupt("invalid_publisher_lock")
            until = time.monotonic() + 5
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= until:
                        raise PublishRejected("publisher_busy")
                    time.sleep(0.02)
            if _read(self.root / ".owner", META_LIMIT) != OWNER:
                raise PublicationCorrupt("publisher_owner_changed")
            yield
        finally:
            os.close(fd)

    def _object(self, directory, checksum):
        if not _hex(checksum):
            raise PublicationCorrupt("invalid_payload_hash")
        path = self._path(str((directory / "objects" / (checksum + ".bin")).relative_to(self.root)))
        raw = _read(path, MAX_OBJECT_BYTES)
        if raw is None or _sha(raw) != checksum:
            raise PublicationCorrupt("publication_object_missing_or_changed")
        return raw

    def _current(self, directory, namespace, target):
        pointer = _document(self._path(str((directory / "current.json").relative_to(self.root))))
        if pointer is None:
            return None
        try:
            if (pointer["kind"] != "batch_v3_current" or pointer["namespace"] != namespace
                    or pointer["target"] != target or not _hex(pointer["command_id"])
                    or not _hex(pointer["job_id"]) or type(pointer["fence_token"]) is not int
                    or pointer["fence_token"] <= 0 or type(pointer["generation"]) is not int
                    or pointer["generation"] <= 0
                    or pointer["command_id"] != _command_id(namespace, pointer["job_id"], pointer["sha256"])
                    or stamp(pointer["source_at"]) > stamp(pointer["published_at"]) + timedelta(seconds=1)
                    or stamp(pointer["published_at"]) > _now() + timedelta(seconds=1)):
                raise ValueError()
            self._object(directory, pointer["sha256"])
        except (KeyError, TypeError, ValueError) as exc:
            raise PublicationCorrupt("invalid_current_publication") from exc
        return pointer

    def _receipt(self, directory, namespace, target, command_id, checksum):
        path = self._path(str((directory / "receipts" / (command_id + ".json")).relative_to(self.root)))
        receipt = _document(path)
        if receipt is None:
            return None
        try:
            if (receipt["kind"] != "batch_v3_publication_receipt"
                    or receipt["namespace"] != namespace or receipt["target"] != target
                    or receipt["command_id"] != command_id or receipt["sha256"] != checksum
                    or receipt["readback_sha256"] != checksum or receipt["verified"] is not True
                    or receipt["verification_scope"] != "isolated_filesystem"
                    or receipt["production_qualified"] is not False
                    or not stamp(receipt["published_at"]) <= stamp(receipt["readback_at"]) <= _now() + timedelta(seconds=1)):
                raise ValueError()
            self._object(directory, checksum)
        except (KeyError, TypeError, ValueError) as exc:
            raise PublicationCorrupt("invalid_publication_receipt") from exc
        return receipt

    def _finish_receipt(self, directory, pointer, *, reconciled):
        namespace, target = pointer["namespace"], pointer["target"]
        receipt = self._receipt(directory, namespace, target, pointer["command_id"], pointer["sha256"])
        if receipt:
            if any(receipt.get(key) != pointer[key] for key in
                   ("command_id", "sha256", "source_at", "published_at", "job_id", "generation", "fence_token")):
                raise PublicationCorrupt("pointer_receipt_disagree")
            return receipt
        self._object(directory, pointer["sha256"])
        if self._current(directory, namespace, target) != pointer:
            raise PublicationCorrupt("current_pointer_changed_during_readback")
        receipt = {**pointer, "kind": "batch_v3_publication_receipt",
                   "verified": True, "readback_sha256": pointer["sha256"],
                   "readback_at": max(_now(), stamp(pointer["published_at"])).isoformat(),
                   "verification_scope": "isolated_filesystem", "production_qualified": False,
                   "reconciled": reconciled}
        _immutable(directory / "receipts" / (pointer["command_id"] + ".json"), _seal(receipt))
        return receipt

    def current(self, namespace, target):
        directory = self._target(namespace, target)
        if directory is None:
            return None
        with self._locked(directory):
            return self._current(directory, namespace, target)

    def _reconcile(self, directory, namespace, target, command_id, checksum):
        pointer = self._current(directory, namespace, target)
        receipt = self._receipt(directory, namespace, target, command_id, checksum)
        if receipt is not None:
            if pointer is None:
                raise PublicationCorrupt("receipt_without_current_pointer")
            if pointer["command_id"] == command_id:
                return self._finish_receipt(directory, pointer, reconciled=True)
            return receipt
        if pointer is None or pointer["command_id"] != command_id:
            return None
        if pointer["sha256"] != checksum:
            raise PublishRejected("same_command_different_payload")
        return self._finish_receipt(directory, pointer, reconciled=True)

    def reconcile(self, namespace, target, command_id, sha256):
        if not _hex(command_id) or not _hex(sha256):
            raise PublishRejected("invalid_publication_identity")
        directory = self._target(namespace, target)
        if directory is None:
            return None
        with self._locked(directory):
            return self._reconcile(directory, namespace, target, command_id, sha256)

    def publish(self, lease, command, payload, guard):
        if not isinstance(command, dict) or not isinstance(payload, bytes) or not 0 < len(payload) <= MAX_OBJECT_BYTES:
            raise PublishRejected("invalid_publication_payload")
        try:
            namespace, target = command["namespace"], command["target"]
            checksum, command_id = command["sha256"], command["command_id"]
            expected = command["expected_current_sha256"]
            source = stamp(command["source_at"])
            if (namespace != lease.job["namespace"] or target != lease.job["batch"] + "--" + lease.job["scope"]
                    or not _hex(command_id) or not _hex(checksum) or checksum != _sha(payload)
                    or not _hex(lease.job_id) or command["fence_token"] != lease.fence_token
                    or lease.job.get("job_id") != lease.job_id
                    or type(lease.generation) is not int or lease.generation <= 0
                    or type(lease.fence_token) is not int or lease.fence_token <= 0
                    or command_id != _command_id(namespace, lease.job_id, checksum)
                    or type(command["fence_token"]) is not int or command["fence_token"] <= 0
                    or expected is not None and not _hex(expected)
                    or source > _now() + timedelta(seconds=1)
                    or lease.job["batch"] == "melon" and source != stamp(lease.job["due_at"])):
                raise ValueError()
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise PublishRejected("publication_scope_or_identity_mismatch") from exc
        if not hasattr(guard, "__enter__") or not hasattr(guard, "__exit__"):
            raise PublishRejected("publication_guard_required")
        directory = self._target(namespace, target, create=True)
        intent = {"namespace": namespace, "target": target, "command_id": command_id,
                  "sha256": checksum, "source_at": source.isoformat(), "job_id": lease.job_id}
        with self._locked(directory):
            intent_path = directory / "commands" / (command_id + ".json")
            previous_intent = _document(intent_path)
            if previous_intent is not None and previous_intent != intent:
                raise PublishRejected("same_command_different_intent")
            receipt = self._reconcile(directory, namespace, target, command_id, checksum)
            if receipt:
                if any(receipt.get(key) != value for key, value in intent.items()):
                    raise PublishRejected("same_command_different_intent")
                return receipt
            current = self._current(directory, namespace, target)
            if expected != (current["sha256"] if current else None):
                raise PublishRejected("publication_compare_and_swap_conflict")
            if current and (lease.fence_token <= current["fence_token"] or source < stamp(current["source_at"])):
                raise PublishRejected("stale_publication_owner_or_source")
            # Preserve the previous activation receipt before advancing a pointer.
            # This also resolves a crash between that activation and its receipt.
            if current:
                self._finish_receipt(directory, current, reconciled=True)
            _immutable(directory / "objects" / (checksum + ".bin"), payload)
            _immutable(intent_path, _seal(intent))
            with guard as authority:
                try:
                    now = _now()
                    db_now = stamp(authority["db_now"])
                    if (authority["job_id"] != lease.job_id or authority["namespace"] != namespace
                            or authority["batch"] + "--" + authority["scope"] != target
                            or authority["owner"] != lease.owner or authority["generation"] != lease.generation
                            or type(authority["generation"]) is not int or type(authority["fence_token"]) is not int
                            or str(authority["active_attempt_id"]) != lease.attempt_id
                            or authority["fence_token"] != lease.fence_token or authority["phase"] != "publishing"
                            or authority["state"] != "running" or abs((now - db_now).total_seconds()) > 1
                            or stamp(authority["deadline_at"]) <= now or stamp(authority["lease_until"]) <= now
                            or authority["batch"] == "melon" and source != stamp(authority["due_at"])):
                        raise ValueError()
                    # Recheck the physical pointer immediately before activation.
                    if self._current(directory, namespace, target) != current:
                        raise ValueError()
                except (ValueError, KeyError, TypeError) as exc:
                    raise PublishRejected("publication_authority_expired_or_changed") from exc
                activation_at = max(_now(), db_now)
                if (stamp(authority["deadline_at"]) <= activation_at
                        or stamp(authority["lease_until"]) <= activation_at):
                    raise PublishRejected("publication_deadline_elapsed")
                pointer = {**intent, "kind": "batch_v3_current", "generation": lease.generation,
                           "fence_token": lease.fence_token, "expected_current_sha256": expected,
                           "published_at": activation_at.isoformat()}
                atomic_write(directory / "current.json", _seal(pointer))
            # No Store call or network operation occurs during the DB guard.
            return self._finish_receipt(directory, pointer, reconciled=False)
