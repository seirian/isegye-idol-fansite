"""One bounded public request per chart attempt, with actual source-clock validation.

The fixed-origin transport is deliberately direct. It does not inherit ambient
proxy settings or credentials. An explicitly approved egress proxy would need a
separate transport contract; unavailable direct routing is not evidence of an
upstream outage. DNS-address fallback is connection establishment, never an
additional HTTP request or a second TLS attempt.
"""
from datetime import datetime, timezone
import hashlib
import http.client
import ipaddress
import math
import socket
import ssl
import time
from urllib.parse import urlsplit
from email.utils import parsedate_to_datetime
from .config import canonical, stamp

URLS = {"melon_top100": "https://www.melon.com/chart/index.htm",
        "melon_hot100": "https://www.melon.com/chart/hot100/index.htm?chartType=D100"}
MAX_CONNECTION_CANDIDATES = 8


class CaptureError(RuntimeError):
    def __init__(self, reason, *, retryable=False, detail=None):
        super().__init__(reason)
        self.reason, self.retryable, self.detail = reason, retryable, detail or {}


def _approved_candidates(addresses):
    """Validate one resolver snapshot and retain its order, without re-resolving."""
    unique, seen = [], set()
    for family, socktype, proto, _canonname, address in addresses:
        try:
            ip = ipaddress.ip_address(address[0])
            expected_version = {socket.AF_INET: 4, socket.AF_INET6: 6}.get(family)
            approved = (ip.is_global and ip.version == expected_version and
                        socktype == socket.SOCK_STREAM and address[1] == 443)
        except (ValueError, IndexError, TypeError):
            approved = False
        if not approved:
            # Preserve the existing fail-closed rule for mixed public/private
            # DNS answers, including answers beyond the attempted-candidate cap.
            raise CaptureError("unapproved_source_address")
        key = (family, socktype, proto, tuple(address))
        if key not in seen:
            seen.add(key)
            unique.append((family, socktype, proto, address))
    if not unique:
        raise CaptureError("unapproved_source_address")
    return unique


def _connect_candidates(candidates, timeout, timings):
    """Share one TCP deadline among finite, approved resolver-order candidates."""
    deadline = time.monotonic() + timeout
    last_error = None
    for index, (family, socktype, proto, address) in enumerate(candidates):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("tcp_connection_budget_exhausted")
        # Reserve a share for each remaining candidate. A blackholed first
        # address must not consume the entire deadline before fallback is tried.
        before = time.monotonic()
        attempt = {"family": "IPv4" if family == socket.AF_INET else "IPv6",
                   "budget_ms": 0}
        timings["attempt_count"] += 1
        sock, connected = None, False
        try:
            sock = socket.socket(family, socktype, proto)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("tcp_connection_budget_exhausted")
            candidate_timeout = remaining / (len(candidates) - index)
            attempt["budget_ms"] = round(candidate_timeout * 1000)
            sock.settimeout(candidate_timeout)
            sock.connect(address)
            # Enforce the deadline even if a platform/socket implementation
            # returns a late success. Never send TLS/HTTP after that deadline.
            if time.monotonic() > deadline:
                raise TimeoutError("tcp_connection_budget_exhausted")
            connected = True
            attempt["outcome"] = "connected"
            return sock
        except OSError as exc:
            attempt["outcome"] = type(exc).__name__
            last_error = exc
        finally:
            attempt["elapsed_ms"] = round((time.monotonic() - before) * 1000)
            timings["connection_attempts"].append(attempt)
            if sock is not None and not connected:
                sock.close()
    if last_error is not None:
        raise last_error
    raise TimeoutError("tcp_connection_budget_exhausted")


def fetch_chart(kind, *, timeout=12, max_bytes=4_000_000):
    """Bounded TCP-address fallback, followed by at most one TLS/HTTP attempt."""
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("A finite positive transport timeout is required")
    url = urlsplit(URLS[kind])
    timings = {"transport": "direct", "proxy_used": False, "tcp_budget_ms": round(timeout * 1000),
               "candidate_limit": MAX_CONNECTION_CANDIDATES, "dns_answer_count": 0, "candidate_count": 0,
               "eligible_candidate_count": 0, "attempt_count": 0, "connection_attempts": []}
    phase, connection, sock = "dns", None, None
    started = time.monotonic()
    before = started
    try:
        before = time.monotonic()
        addresses = socket.getaddrinfo(url.hostname, 443, type=socket.SOCK_STREAM)
        timings["dns_ms"] = round((time.monotonic() - before) * 1000)
        timings["dns_answer_count"] = len(addresses)
        candidates = _approved_candidates(addresses)
        timings["candidate_count"] = len(candidates)
        candidates = candidates[:MAX_CONNECTION_CANDIDATES]
        timings["eligible_candidate_count"] = len(candidates)
        phase, before = "connect", time.monotonic()
        sock = _connect_candidates(candidates, timeout, timings)
        timings["connect_ms"] = round((time.monotonic() - before) * 1000)
        phase, before = "tls", time.monotonic()
        # The shared budget above applies to TCP establishment. Keep the
        # existing per-phase TLS/HTTP timeout once a connection has succeeded.
        sock.settimeout(timeout)
        sock = ssl.create_default_context().wrap_socket(sock, server_hostname=url.hostname)
        timings["tls_ms"] = round((time.monotonic() - before) * 1000)
        connection = http.client.HTTPSConnection(url.hostname, timeout=timeout)
        connection.sock = sock
        connection.auto_open = 0  # Never resolve/connect again inside http.client.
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
        timings.setdefault(phase + "_ms", round((time.monotonic() - before) * 1000))
        timings["total_ms"] = round((time.monotonic() - started) * 1000)
        exc.detail.update({"phase": phase, "timings": timings})
        raise
    except (OSError, ssl.SSLError, http.client.HTTPException) as exc:
        timings.setdefault(phase + "_ms", round((time.monotonic() - before) * 1000))
        timings["total_ms"] = round((time.monotonic() - started) * 1000)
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
