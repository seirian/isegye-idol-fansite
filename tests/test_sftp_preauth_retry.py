"""Safe pre-authentication SSH banner retry used by deployment, albums and monitor."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import inour_sftp as d


class SSHException(Exception):
    pass


class BoundedBannerRetry(unittest.TestCase):
    def exercise(self, errors, failing=None):
        sockets = [Mock(name=f"socket-{i}") for i in range(len(errors))]
        transports = [Mock(name=f"transport-{i}") for i in range(len(errors))]
        for transport, error in zip(transports, errors):
            transport.start_client.side_effect = error
        fake = SimpleNamespace(SSHException=SSHException,
                               Transport=Mock(side_effect=transports))
        resources = []
        with patch.object(d.socket, "create_connection", side_effect=sockets) as connect, \\
                patch.object(d.time, "sleep") as sleep:
            if failing is None:
                value = d.open_pre_auth_transport(fake, resources,
                                                 connect_timeout=30, banner_timeout=30, auth_timeout=30)
                self.assertIs(value, transports[-1])
                self.assertEqual(resources, [sockets[-1], transports[-1]])
            else:
                with self.assertRaises(type(failing)) as raised:
                    d.open_pre_auth_transport(fake, resources,
                                              connect_timeout=30, banner_timeout=30, auth_timeout=30)
                self.assertIs(raised.exception, failing)
                self.assertEqual(resources, [])
            self.assertEqual(connect.call_count, len(errors))
            self.assertEqual(sleep.call_count, len(errors) - 1)
            if len(errors) == 2:
                sleep.assert_called_once_with(2)
        for index, (sock, trans) in enumerate(zip(sockets, transports)):
            trans.start_client.assert_called_once_with(timeout=30)
            self.assertEqual(trans.banner_timeout, 30)
            self.assertEqual(trans.auth_timeout, 30)
            self.assertEqual(trans.get_security_options().key_types, ("ssh-ed25519",))
            trans.auth_password.assert_not_called()
            trans.get_remote_server_key.assert_not_called()
            if errors[index] is None:
                sock.close.assert_not_called()
                trans.close.assert_not_called()
            else:
                sock.close.assert_called_once()
                trans.close.assert_called_once()

    def test_success_does_not_retry(self):
        self.exercise([None])

    def test_one_banner_failure_then_success(self):
        self.exercise([SSHException("Error reading SSH protocol banner"), None])

    def test_repeated_banner_failure_is_terminal(self):
        last = SSHException("Error reading SSH protocol banner")
        self.exercise([SSHException("Error reading SSH protocol banner"), last], last)

    def test_unrelated_ssh_failure_is_not_retried(self):
        err = SSHException("Host key negotiation error")
        self.exercise([err], err)

    def test_other_errors_are_not_retried(self):
        err = RuntimeError("connection aborted")
        self.exercise([err], err)

    def test_socket_failure_is_not_retried(self):
        err = OSError("connect failed")
        fake = SimpleNamespace(SSHException=SSHException,
                               Transport=Mock())
        with patch.object(d.socket, "create_connection", side_effect=err) as connect, \\
                patch.object(d.time, "sleep") as sleep:
            with self.assertRaises(OSError):
                d.open_pre_auth_transport(fake, [], connect_timeout=15)
            connect.assert_called_once()
            sleep.assert_not_called()
            fake.Transport.assert_not_called()

    def test_constructor_failure_closes_socket(self):
        err = RuntimeError("Transport setup failed")
        sock = Mock()
        fake = SimpleNamespace(SSHException=SSHException,
                               Transport=Mock(side_effect=err))
        with patch.object(d.socket, "create_connection", return_value=sock), \\
                patch.object(d.time, "sleep") as sleep:
            with self.assertRaises(RuntimeError):
                d.open_pre_auth_transport(fake, [], connect_timeout=15)
            sock.close.assert_called_once()
            sleep.assert_not_called()

    def test_callers_still_pin_host_key_before_authentication(self):
        root = Path(__file__).resolve().parents[1] / "scripts"
        for name in ("album_runtime.py", "deploy_google_access.py", "deploy_batch_monitor.py"):
            code = (root / name).read_text()
            self.assertIn("d.open_pre_auth_transport", code, name)
            self.assertLess(code.index("d.open_pre_auth_transport"),
                            code.index("get_remote_server_key()"), name)
            self.assertLess(code.index("get_remote_server_key()"),
                            code.index("auth_password("), name)


if __name__ == "__main__":
    unittest.main()
