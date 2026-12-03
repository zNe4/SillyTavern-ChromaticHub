"""Boundary and HTTP interpretation tests using fabricated observations."""

from email.message import Message
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import supervisor


def mountinfo():
    entries = [
        ("/newroot", "/", "ro,nosuid,nodev", "tmpfs", "rw"),
        ("/", "/usr", "ro,nosuid,nodev", "ext4", "rw"),
        ("/", "/st", "ro,nosuid,nodev", "ext4", "rw"),
        ("/bindfile", "/supervisor.py", "ro,nosuid,nodev", "tmpfs", "rw"),
        ("/", "/work", "rw,nosuid,nodev", "tmpfs", "rw,size=2097152k"),
        ("/", "/tmp", "rw,nosuid,nodev", "tmpfs", "rw,size=524288k"),
        ("/", "/proc", "rw,nosuid,nodev,noexec", "proc", "rw"),
        ("/sys", "/proc/sys", "ro,nosuid,nodev,noexec", "proc", "rw"),
        ("/", "/dev", "rw,nosuid,nodev", "tmpfs", "rw"),
        ("/", "/dev/pts", "rw,nosuid,noexec", "devpts", "rw"),
        *((f"/{name}", f"/dev/{name}", "rw,nosuid", "devtmpfs", "rw")
          for name in ("null", "zero", "full", "random", "urandom", "tty")),
    ]
    return "\n".join(f"{idx} 1 0:{idx} {root} {path} {options} - {fs} {fs} {superopts}"
                     for idx, (root, path, options, fs, superopts) in enumerate(entries, 1))


def response(status, data=None, cache=False):
    headers = Message()
    if cache:
        headers["Cache-Control"] = "no-store"
    return status, headers, b"Forbidden" if data is None else json.dumps(data).encode()


class SupervisorTests(unittest.TestCase):
    def test_mount_probe_rejects_nested_extra_writable_and_shared_mounts(self):
        valid = mountinfo()
        self.assertIn("/st", supervisor.assess_mounts(valid))
        for invalid in (
                valid + "\n60 1 8:1 /dev /st/sub ro,nosuid,nodev - ext4 /dev/mock rw",
                valid.replace("/st ro", "/st rw"),
                valid.replace("/usr ro,nosuid,nodev -", "/usr ro,nosuid,nodev master:2 -"),
                valid.replace("size=2097152k", "size=1024k"),
                valid.replace("/proc/sys ro", "/proc/sys rw"),
        ):
            with self.subTest(invalid=invalid[-80:]), self.assertRaises(supervisor.CheckFailed):
                supervisor.assess_mounts(invalid)

    def test_boundary_failure_precedes_node_and_fixture_work(self):
        with (patch.object(supervisor, "check_boundary", side_effect=supervisor.CheckFailed("boundary mismatch")),
              patch.object(supervisor, "emit") as emit,
              patch.object(supervisor, "verify_node") as node,
              patch.object(supervisor, "prepare_roots") as prepare,
              patch.object(supervisor.subprocess, "Popen") as spawn):
            self.assertEqual(supervisor.main({}), 1)
        emit.assert_called_once_with("failure", phase="boundary", reason="boundary mismatch")
        node.assert_not_called()
        prepare.assert_not_called()
        spawn.assert_not_called()

    def test_g5_disabled_and_accounts_responses(self):
        client = Mock()
        client.request.return_value = response(503, {"ok": False, "code": "HTTP_DISABLED", "recoverable": False})
        self.assertEqual(supervisor.check_http("disabled", client),
                         {"resolve": {"status": 503, "code": "HTTP_DISABLED"}})
        client.request.side_effect = (response(403), response(200, {"handle": "default-user"}),
                                      response(200, supervisor.UNBOUND, cache=True))
        self.assertEqual(supervisor.check_http("multi-user", client),
                         {"anonymous": {"status": 403}, "login": {"status": 200},
                          "resolve": {"status": 200, "code": "UNBOUND", "noStore": True}})
        self.assertEqual(client.obtain_token.call_count, 3)

    def test_g5_enabled_checks_codes_and_csrf(self):
        client = Mock()
        denied = response(403, {"ok": False, "code": "WRITES_DISABLED", "recoverable": False})
        replies = (
            response(200, supervisor.UNBOUND, cache=True),
            response(200, {"ok": True, "value": {"candidates": []}}, cache=True),
            *[denied] * 4, response(403), response(403)
        )
        client.request.side_effect = replies
        result = supervisor.check_http("enabled", client)
        self.assertEqual(result["clone"], {"status": 403, "code": "WRITES_DISABLED"})
        self.assertEqual([call.kwargs for call in client.request.call_args_list[-2:]],
                         [{"csrf": "missing"}, {"csrf": "invalid"}])
        client.request.side_effect = (response(200, supervisor.UNBOUND), *replies[1:])
        with self.assertRaisesRegex(supervisor.CheckFailed, "no-store"):
            supervisor.check_http("enabled", client)
        client.request.side_effect = (*replies[:2], response(403, {"ok": False, "code": "UNEXPECTED"}), *replies[3:])
        with self.assertRaisesRegex(supervisor.CheckFailed, "unexpected JSON"):
            supervisor.check_http("enabled", client)

    def test_fixture_audit_rejects_sidecar_and_changed_card(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            fixture = supervisor.fixture_path(root)
            fixture.parent.mkdir(parents=True)
            fixture.write_bytes(supervisor.PNG)
            with patch.object(supervisor, "PLUGIN", fixture), patch.object(supervisor, "ENTRY_SHA", supervisor.PNG_SHA):
                self.assertTrue(supervisor.check_integrity(root)["sidecarAbsent"])
                (root / "chromaticHub").symlink_to("missing")
                with self.assertRaisesRegex(supervisor.CheckFailed, "sidecar"):
                    supervisor.check_integrity(root)
                (root / "chromaticHub").unlink()
                fixture.write_bytes(b"changed")
                with self.assertRaisesRegex(supervisor.CheckFailed, "PNG changed"):
                    supervisor.check_integrity(root)

    def test_stalled_server_is_killed_and_reaped(self):
        proc = Mock(pid=3412)
        proc.poll.return_value = None
        proc.wait.side_effect = (subprocess.TimeoutExpired("synthetic", 15), -9)
        with patch.object(supervisor.os, "killpg") as kill:
            self.assertFalse(supervisor.terminate_server(proc))
        proc.terminate.assert_called_once()
        kill.assert_called_once_with(3412, supervisor.signal.SIGKILL)
        self.assertEqual(proc.wait.call_count, 2)
