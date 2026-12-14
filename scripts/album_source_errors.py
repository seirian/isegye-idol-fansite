"""Credential-free bounded diagnostics for album public-source reads.

Never persist exception bodies, reason strings, response bodies or signed URLs.
These labels describe the observed error, not the root cause of an outage.
"""
import socket
import ssl
from urllib.error import HTTPError, URLError


def failure_class(exc):
    if isinstance(exc, HTTPError):
        code = exc.code
        return 'http_status_' + str(code) if type(code) is int and 100 <= code <= 599 else 'http_error'
    reason = exc.reason if isinstance(exc, URLError) else exc
    if isinstance(reason, socket.gaierror):
        return 'dns'
    if isinstance(reason, (socket.timeout, TimeoutError)):
        return 'timeout'
    if isinstance(reason, ssl.SSLError):
        return 'tls'
    if isinstance(reason, ConnectionError):
        return 'connection'
    if isinstance(exc, URLError):
        return 'network'
    if isinstance(exc, ValueError):
        return 'source_validation'
    return 'unexpected'


def diagnostic(exc):
    return {'error': type(exc).__name__, 'errorClass': failure_class(exc)}
