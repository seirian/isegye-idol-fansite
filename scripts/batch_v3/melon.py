"""One bounded public request per chart attempt, with actual source-clock validation."""
from datetime import datetime, timezone
import hashlib
import http.client
import ipaddress
import socket
import ssl
import time
from urllib.parse import urlsplit
from email.utils import parsedate_to_datetime
from .config import canonical, stamp

URLS = {"melon_top100": "https://www.melon.com/chart/index.htm",
        "melon_hot100": "https://www.melon.com/chart/hot100/index.htm?chartType=D100"}


class CaptureError(RuntimeError):
    def __init__(self, reason, *, retryable=False, detail=None):
        super().__init__(reason)
        self.reason, self.retryable, self.detail = reason, retryable, detail or {}


def fetch_chart(kind, *, timeout=12, max_bytes=4_000_000):
    """No redirects, cookies, login, proxy rotation or nested retry loop."""
    url = urlsplit(URLS[kind])
    timings, phase, connection, sock = {}, "dns", None, None
    started = time.monotonic()
    try:
        before = time.monotonic()
        addresses = socket.getaddrinfo(url.hostname, 443, type=socket.SOCK_STREAM)
        timings["dns_ms"] = round((time.monotonic() - before) * 1000)
        if not addresses or any(not ipaddress.ip_address(item[4][0]).is_global for item in addresses):
            raise CaptureError("unapproved_source_address")
        # A single bounded connection attempt; job-level retry owns the retry budget.
        family, socktype, proto, _, address = sorted(addresses, key=lambda item: item[0] != socket.AF_INET)[0]
        phase, before = "connect", time.monotonic()
        sock = socket.socket(family, socktype, proto)
        sock.settimeout(timeout)
        sock.connect(address)
        timings["connect_ms"] = round((time.monotonic() - before) * 1000)
        phase, before = "tls", time.monotonic()
        sock = ssl.create_default_context().wrap_socket(sock, server_hostname=url.hostname)
        timings["tls_ms"] = round((time.monotonic() - before) * 1000)
        connection = http.client.HTTPSConnection(url.hostname, timeout=timeout)
        connection.sock = sock
        phase, before = "headers", time.monotonic()
        connection.request("GET", url.path + ("?" + url.query if url.query else ""), headers={
            "User-Agent": "Mozilla/5.0 (compatible; ISEGYE-Archive-Review/3.0)",
            "Accept": "text/html", "Accept-Encoding": "identity"})
        response = connection.getresponse()
        timings["headers_ms"] = round((time.monotonic() - before) * 1000)
        if response.status != 200:
            retry_after = str(response.getheader("Retry-After", ""))[:80]
            retry_seconds = 0
            if retry_after:
                try:
                    retry_seconds = int(retry_after) if retry_after.isdigit() else max(
                        0, (stamp(parsedate_to_datetime(retry_after)) - datetime.now(timezone.utc)).total_seconds())
                except (ValueError, TypeError):
                    retry_seconds = 3600
            raise CaptureError("http_" + str(response.status),
                               retryable=response.status in (408, 429, 500, 502, 503, 504) and retry_seconds <= 900,
                               detail={"http_status": response.status,
                                       "retry_after": retry_after, "retry_after_seconds": retry_seconds})
        phase, before = "body", time.monotonic()
        raw = response.read(max_bytes + 1)
        timings["body_ms"] = round((time.monotonic() - before) * 1000)
        if not 0 < len(raw) <= max_bytes:
            raise CaptureError("invalid_response_size")
        timings["total_ms"] = round((time.monotonic() - started) * 1000)
        return raw, timings
    except CaptureError as exc:
        exc.detail.update({"phase": phase, "timings": timings})
        raise
    except (OSError, ssl.SSLError, http.client.HTTPException) as exc:
        raise CaptureError("source_transport", retryable=True,
                           detail={"phase": phase, "type": type(exc).__name__, "timings": timings}) from None
    finally:
        if connection:
            connection.close()
        elif sock:
            sock.close()


def validate_chart(kind, due_at, raw, collected_at=None):
    from collect_album_domestic import chart_rows
    from bs4 import BeautifulSoup
    collected_at = stamp(collected_at or datetime.now(timezone.utc))
    due_at = stamp(due_at)
    if kind not in URLS or due_at.minute or due_at.second or due_at.microsecond:
        raise CaptureError("invalid_source_slot")
    if collected_at < due_at:
        raise CaptureError("source_before_observation")
    try:
        html = raw.decode("utf-8", errors="strict")
        rows = BeautifulSoup(html, "html.parser").select("tr[data-song-no]")
        if len(rows) != 100 or len({row.get("data-song-no") for row in rows}) != 100:
            raise CaptureError("duplicate_or_missing_physical_rows")
        ranks, source_at = chart_rows(html, "melon", collected_at, 100)
        if stamp(source_at) != due_at:
            raise CaptureError("wrong_source_hour", retryable=stamp(source_at) < due_at)
        if len(ranks) != 100 or len(set(ranks)) != 100 or set(ranks.values()) != set(range(1, 101)):
            raise CaptureError("incomplete_source_chart")
    except CaptureError:
        raise
    except (ValueError, UnicodeError, KeyError, TypeError) as exc:
        raise CaptureError("source_validation", detail={"type": type(exc).__name__}) from None
    return {"schemaVersion": 3, "sourceType": "melon_public_full_chart",
            "checkedAt": collected_at.isoformat(), "charts": {kind: {
                "source": URLS[kind], "sourceAt": source_at,
                "responseSha256": hashlib.sha256(raw).hexdigest(),
                "rows": [[ident, rank] for ident, rank in sorted(ranks.items(), key=lambda p: p[1])]}}}
