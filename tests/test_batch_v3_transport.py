"""Offline TCP fallback tests using real HTTP serialization and a virtual clock."""
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch
import errno
import io
import socket
import ssl
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from batch_v3 import melon


def ipv4(address):
    return (socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 443))


def ipv6(address):
    return (socket.AF_INET6, socket.SOCK_STREAM, 6, "", (address, 443, 0, 0))


class Clock:
    def __init__(self):
        self.current = 0.0

    def __call__(self):
        return self.current

    def advance(self, seconds):
        self.current += seconds


class TestSocket:
    """An observable stream: never creates an OS socket or performs DNS."""
    def __init__(self, clock, behavior, response, family):
        self.clock, self.behavior, self.response, self.family = clock, behavior, response, family
        self.timeout = None
        self.timeouts, self.sent = [], []
        self.address = None
        self.closed = 0
        self.tls = False

    def settimeout(self, value):
        self.timeout = value
        self.timeouts.append(value)

    def connect(self, address):
        self.address = address
        if self.behavior == "timeout":
            self.clock.advance(self.timeout)
            raise TimeoutError("synthetic timeout; no network")
        if self.behavior == "unreachable":
            self.clock.advance(0.01)
            raise OSError(errno.ENETUNREACH, "synthetic unreachable; no network")
        if self.behavior == "late_success":
            self.clock.advance(30)
            return
        self.clock.advance(0.02)

    def sendall(self, data):
        if self.closed or not self.tls:
            raise AssertionError("HTTP must use a live TLS socket")
        self.sent.append(bytes(data))

    def makefile(self, mode):
        if mode != "rb":
            raise AssertionError("unexpected socket file mode")
        return io.BytesIO(self.response)

    def close(self):
        self.closed += 1


class TransportTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.sockets = []
        self.tls_hosts = []
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch("batch_v3.melon.time.monotonic", side_effect=self.clock))

    def transport(self, addresses, behaviors, *, status=200, tls_error=None):
        self.resolver = self.stack.enter_context(patch("batch_v3.melon.socket.getaddrinfo", return_value=addresses))
        body = b"fixture source bytes"
        response = (f"HTTP/1.1 {status} Fixture\r\nContent-Length: {len(body)}\r\n"
                    "Connection: close\r\nRetry-After: 120\r\n\r\n").encode() + body
        pending = iter(behaviors)

        def create(family, kind, protocol):
            self.assertEqual(kind, socket.SOCK_STREAM)
            self.assertEqual(protocol, 6)
            value = TestSocket(self.clock, next(pending), response, family)
            self.sockets.append(value)
            return value

        self.factory = self.stack.enter_context(patch("batch_v3.melon.socket.socket", side_effect=create))

        class Context:
            def wrap_socket(_, stream, *, server_hostname):
                self.tls_hosts.append(server_hostname)
                if tls_error:
                    self.clock.advance(0.3)
                    raise tls_error
                stream.tls = True
                return stream

        self.tls_factory = self.stack.enter_context(patch("batch_v3.melon.ssl.create_default_context", return_value=Context()))
        return body

    def requests(self):
        return b"".join(chunk for stream in self.sockets for chunk in stream.sent)

    def test_first_address_timeout_second_connects_with_one_get_and_original_hostname(self):
        addresses = [ipv4("93.184.215.14"), ipv4("1.1.1.1")]
        expected = self.transport(addresses, ["timeout", "success"])
        raw, timings = melon.fetch_chart("melon_top100")
        self.assertEqual(raw, expected)
        self.assertEqual([s.address for s in self.sockets], [row[4] for row in addresses])
        self.assertEqual(timings["candidate_count"], 2)
        self.assertEqual(timings["attempt_count"], 2)
        self.assertEqual(timings["connection_attempts"][0]["outcome"], "TimeoutError")
        self.assertEqual(timings["connection_attempts"][0]["elapsed_ms"], 6000)
        self.assertLessEqual(self.clock.current, 12)
        self.assertEqual(self.requests().count(b"GET "), 1)
        self.assertIn(b"GET /chart/index.htm HTTP/1.1\r\n", self.requests())
        self.assertIn(b"Host: www.melon.com\r\n", self.requests())
        self.assertEqual(self.tls_hosts, ["www.melon.com"])
        self.resolver.assert_called_once_with("www.melon.com", 443, type=socket.SOCK_STREAM)
        self.tls_factory.assert_called_once_with()
        self.assertTrue(all(s.closed == 1 for s in self.sockets))

    def test_all_time_out_with_one_shared_budget_deduplication_and_eight_candidate_cap(self):
        addresses = [ipv4("8.8.8." + str(i)) for i in range(1, 11)]
        supplied = [addresses[0], addresses[0], *addresses[1:]]
        self.transport(supplied, ["timeout"] * 8)
        with self.assertRaises(melon.CaptureError) as caught:
            melon.fetch_chart("melon_top100")
        error = caught.exception
        self.assertEqual(error.reason, "source_transport")
        self.assertEqual(error.detail["phase"], "connect")
        self.assertEqual(error.detail["type"], "TimeoutError")
        timings = error.detail["timings"]
        self.assertEqual(timings["dns_answer_count"], 11)
        self.assertEqual(timings["candidate_count"], 10)
        self.assertEqual(timings["eligible_candidate_count"], 8)
        self.assertEqual(timings["attempt_count"], 8)
        self.assertAlmostEqual(self.clock.current, 12)
        self.assertEqual(timings["connect_ms"], 12000)
        self.assertEqual(timings["total_ms"], 12000)
        self.assertEqual([s.address for s in self.sockets], [row[4] for row in addresses[:8]])
        self.assertEqual(self.requests(), b"")
        self.assertEqual(self.tls_hosts, [])
        self.assertTrue(all(s.closed == 1 for s in self.sockets))

    def test_any_private_dns_candidate_is_rejected_before_connect_even_beyond_cap(self):
        public = [ipv4("8.8.8." + str(i)) for i in range(1, 10)]
        for private in (ipv4("127.0.0.1"), ipv4("10.2.3.4"), ipv6("::1"), ipv6("fd00::1")):
            with self.subTest(private=private[4]):
                self.transport([*public, private], [])
                with self.assertRaises(melon.CaptureError) as caught:
                    melon.fetch_chart("melon_top100")
                self.assertEqual(caught.exception.reason, "unapproved_source_address")
                self.assertEqual(caught.exception.detail["phase"], "dns")
                self.factory.assert_not_called()
                self.tls_factory.assert_not_called()

    def test_reachable_ipv6_keeps_resolver_preference(self):
        self.transport([ipv6("2606:4700:4700::1111"), ipv4("1.1.1.1")], ["success"])
        _, timings = melon.fetch_chart("melon_hot100")
        self.assertEqual(self.sockets[0].family, socket.AF_INET6)
        self.assertEqual(timings["attempt_count"], 1)
        self.assertEqual(timings["connection_attempts"][0]["family"], "IPv6")
        self.assertEqual(self.requests().count(b"GET "), 1)
        self.assertIn(b"GET /chart/hot100/index.htm?chartType=D100 HTTP/1.1\r\n", self.requests())

    def test_unreachable_ipv6_falls_back_to_ipv4_before_any_tls(self):
        self.transport([ipv6("2606:4700:4700::1111"), ipv4("1.1.1.1")], ["unreachable", "success"])
        _, timings = melon.fetch_chart("melon_hot100")
        self.assertEqual([s.family for s in self.sockets], [socket.AF_INET6, socket.AF_INET])
        self.assertEqual(timings["attempt_count"], 2)
        self.assertEqual(timings["connection_attempts"][0]["outcome"], "OSError")
        self.assertEqual(self.tls_hosts, ["www.melon.com"])
        self.assertEqual(self.requests().count(b"GET "), 1)
        self.assertTrue(all(s.closed == 1 for s in self.sockets))

    def test_tls_failure_does_not_retry_another_address_or_send_http(self):
        self.transport([ipv4("1.1.1.1"), ipv4("8.8.8.8")], ["success"],
                       tls_error=ssl.SSLError("synthetic TLS failure"))
        with self.assertRaises(melon.CaptureError) as caught:
            melon.fetch_chart("melon_top100")
        self.assertEqual(caught.exception.detail["phase"], "tls")
        self.assertEqual(caught.exception.detail["timings"]["tls_ms"], 300)
        self.assertEqual(caught.exception.detail["timings"]["attempt_count"], 1)
        self.assertEqual(len(self.sockets), 1)
        self.assertEqual(self.requests(), b"")
        self.assertEqual(self.sockets[0].closed, 1)

    def test_http_failure_never_falls_back_or_retries_get(self):
        self.transport([ipv4("1.1.1.1"), ipv4("8.8.8.8")], ["success"], status=503)
        with self.assertRaises(melon.CaptureError) as caught:
            melon.fetch_chart("melon_top100")
        self.assertEqual(caught.exception.reason, "http_503")
        self.assertEqual(caught.exception.detail["phase"], "headers")
        self.assertEqual(len(self.sockets), 1)
        self.assertEqual(self.requests().count(b"GET "), 1)
        self.assertEqual(self.sockets[0].closed, 1)

    def test_late_connect_success_is_closed_without_tls_or_get(self):
        self.transport([ipv4("1.1.1.1"), ipv4("8.8.8.8")], ["late_success"])
        with self.assertRaises(melon.CaptureError) as caught:
            melon.fetch_chart("melon_top100")
        self.assertEqual(caught.exception.detail["phase"], "connect")
        self.assertEqual(len(self.sockets), 1)
        self.assertEqual(self.sockets[0].closed, 1)
        self.assertEqual(self.tls_hosts, [])
        self.assertEqual(self.requests(), b"")

    def test_dns_error_has_elapsed_phase_timing_and_zero_connection_attempts(self):
        self.transport([], [])

        def dns_failure(*args, **kwargs):
            self.clock.advance(0.4)
            raise socket.gaierror("synthetic DNS failure")

        self.resolver.side_effect = dns_failure
        with self.assertRaises(melon.CaptureError) as caught:
            melon.fetch_chart("melon_top100")
        self.assertEqual(caught.exception.detail["phase"], "dns")
        timings = caught.exception.detail["timings"]
        self.assertEqual(timings["dns_ms"], 400)
        self.assertEqual(timings["attempt_count"], 0)
        self.assertEqual(timings["transport"], "direct")
        self.assertFalse(timings["proxy_used"])
        self.factory.assert_not_called()

    def test_invalid_time_budget_is_rejected_without_network(self):
        self.transport([], [])
        for timeout in (0, -1, float("inf"), float("nan"), True):
            with self.subTest(timeout=timeout), self.assertRaises(ValueError):
                melon.fetch_chart("melon_top100", timeout=timeout)
        self.resolver.assert_not_called()
        self.factory.assert_not_called()


if __name__ == "__main__":
    unittest.main()
