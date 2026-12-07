"""Regression tests for the pre-authentication schedule SSH banner retry."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import publish_schedule_feed as publisher


class SSHException(Exception):
    pass


class ScheduleBannerRetryTests(unittest.TestCase):
    def exercise(self, errors, expected_error=None):
        sockets = [Mock(name=f'socket{i}') for i in range(len(errors))]
        transports = [Mock(name=f'transport{i}') for i in range(len(errors))]
        for transport, error in zip(transports, errors):
            transport.start_client.side_effect = error
        paramiko = SimpleNamespace(Transport=Mock(side_effect=transports),
                                   SSHException=SSHException)
        resources = []
        with patch.object(publisher.socket, 'create_connection', side_effect=sockets) as connect, \
                patch.object(publisher.time, 'sleep') as sleep:
            if expected_error is None:
                result = publisher.start_schedule_transport(paramiko, resources)
                self.assertIs(result, transports[-1])
                self.assertEqual(resources, [sockets[-1], transports[-1]])
            else:
                with self.assertRaises(type(expected_error)) as raised:
                    publisher.start_schedule_transport(paramiko, resources)
                self.assertIs(raised.exception, expected_error)
                self.assertEqual(resources, [])
            self.assertEqual(connect.call_count, len(errors))
            self.assertEqual(sleep.call_count, len(errors)-1)
            if len(errors)==2:
                sleep.assert_called_once_with(2)
        for i, (sock, transport) in enumerate(zip(sockets, transports)):
            transport.auth_password.assert_not_called()
            transport.get_remote_server_key.assert_not_called()
            transport.start_client.assert_called_once_with(timeout=15)
            self.assertEqual(transport.get_security_options().key_types, ('ssh-ed25519',))
            self.assertEqual(transport.banner_timeout, 15)
            self.assertEqual(transport.auth_timeout, 20)
            if errors[i] is not None:
                transport.close.assert_called_once()
                sock.close.assert_called_once()
            else:
                transport.close.assert_not_called()
                sock.close.assert_not_called()

    def test_success_without_retry(self):
        self.exercise([None])

    def test_banner_failure_then_success(self):
        self.exercise([SSHException('Error reading SSH protocol banner'), None])

    def test_second_banner_failure_is_terminal(self):
        error = SSHException('Error reading SSH protocol banner')
        self.exercise([SSHException('Error reading SSH protocol banner'), error], error)

    def test_unrelated_ssh_error_is_not_retried(self):
        error = SSHException('Incompatible ssh peer')
        self.exercise([error], error)

    def test_unexpected_error_is_not_retried(self):
        error = RuntimeError('unexpected')
        self.exercise([error], error)


if __name__ == '__main__':
    unittest.main()
