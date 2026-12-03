"""Owned immutable evidence on a durable mounted volume; direct source-hour index."""
from pathlib import Path
import hashlib
import json
import os
import re
import tempfile
from .config import NAMESPACE, canonical, safe_root, stamp

MAX_OBJECT_BYTES = 32_000_000


def fsync_dir(directory):
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def atomic_write(path, raw):
    """Replace only an owned metadata pointer; never use for immutable evidence."""
    path = Path(path)
    if path.is_symlink():
        raise ValueError("Symlink destination")
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temporary = tempfile.mkstemp(prefix=".pending-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        fsync_dir(path.parent)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


class Archive:
    def __init__(self, root):
        self.root = safe_root(root)
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)

    def _path(self, relative):
        path = self.root / relative
        if not path.resolve().is_relative_to(self.root):
            raise ValueError("Archive path escaped owned root")
        for part in (path, *path.parents):
            if part == self.root.parent:
                break
            if part.is_symlink():
                raise ValueError("Archive symlink rejected")
        return path

    def put(self, namespace, batch, scope, source_at, raw, *, kind="raw"):
        if not NAMESPACE.fullmatch(namespace):
            raise ValueError("Invalid archive namespace")
        if not all(re.fullmatch(r"[a-z][a-z0-9_]{1,50}", name) for name in (batch, scope, kind)):
            raise ValueError("Invalid archive identity")
        if not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_OBJECT_BYTES:
            raise ValueError("Invalid archive bytes")
        checksum = hashlib.sha256(raw).hexdigest()
        source_at = stamp(source_at)
        relative = "/".join((namespace, batch, scope, source_at.strftime("%Y%m%dT%H%M%SZ"),
                             kind + "-" + checksum + ".bin"))
        path = self._path(relative)
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd, temporary = tempfile.mkstemp(prefix=".pending-", dir=path.parent)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(raw)
                handle.flush()
                os.fsync(handle.fileno())
            try:
                # Link is atomic and refuses to replace existing content.
                os.link(temporary, path)
                fsync_dir(path.parent)
            except FileExistsError:
                pass
        finally:
            os.unlink(temporary)
        if path.is_symlink() or path.read_bytes() != raw:
            raise ValueError("Immutable archive content differs")
        return {"path": relative, "sha256": checksum, "bytes": len(raw),
                "indexed_at": source_at.isoformat(), "kind": kind}

    def read(self, reference):
        if (type(reference.get("bytes")) is not int or not 0 < reference["bytes"] <= MAX_OBJECT_BYTES
                or not re.fullmatch(r"[0-9a-f]{64}", reference.get("sha256", ""))):
            raise ValueError("Invalid evidence reference")
        path = self._path(reference["path"])
        if not path.is_file() or path.stat().st_size > MAX_OBJECT_BYTES:
            raise ValueError("Missing or oversized evidence")
        raw = path.read_bytes()
        if len(raw) != reference["bytes"] or hashlib.sha256(raw).hexdigest() != reference["sha256"]:
            raise ValueError("Evidence hash mismatch")
        return raw

    def find(self, namespace, batch, scope, source_at, *, kind="validated"):
        if not NAMESPACE.fullmatch(namespace) or not all(
                re.fullmatch(r"[a-z][a-z0-9_]{1,50}", value) for value in (batch, scope, kind)):
            raise ValueError("Invalid archive lookup identity")
        prefix = "/".join((namespace, batch, scope, stamp(source_at).strftime("%Y%m%dT%H%M%SZ")))
        directory = self._path(prefix)
        result = []
        if directory.is_dir():
            for path in sorted(directory.glob(kind + "-*.bin")):
                if path.is_symlink() or path.stat().st_size > MAX_OBJECT_BYTES:
                    raise ValueError("Invalid archive index entry")
                checksum = path.stem.split("-", 1)[1]
                ref = {"path": str(path.relative_to(self.root)), "sha256": checksum,
                       "bytes": path.stat().st_size, "indexed_at": stamp(source_at).isoformat(), "kind": kind}
                self.read(ref)
                result.append(ref)
        return result
