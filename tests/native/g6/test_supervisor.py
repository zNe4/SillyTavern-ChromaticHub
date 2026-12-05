"""Boundary and HTTP interpretation tests using fabricated observations."""

from contextlib import redirect_stdout
from email.message import Message
import io
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import launcher
import supervisor


HOST_PROPAGATION = {
    "/usr": "master:1",
    "/st": "master:3 propagate_from:1",
    **{f"/dev/{name}": "master:2" for name in ("null", "zero", "full", "random", "urandom", "tty")},
}


def mountinfo(propagation=None):
    lines = """\
20 19 0:41 /newroot / ro,nosuid,nodev,relatime - tmpfs tmpfs rw
21 20 259:2 /usr /usr ro,nosuid,nodev,relatime - ext4 /dev/root rw
22 20 259:3 /synthetic/run/st /st ro,nosuid,nodev,relatime - ext4 /dev/home rw
23 20 0:41 /bindfile /supervisor.py ro,nosuid,nodev,relatime - tmpfs tmpfs rw
24 20 0:42 / /work rw,nosuid,nodev,relatime - tmpfs tmpfs rw,size=2097152k
25 20 0:43 / /tmp rw,nosuid,nodev,relatime - tmpfs tmpfs rw,size=524288k
26 20 0:44 / /proc rw,nosuid,nodev,noexec,relatime - proc proc rw
27 26 0:44 /sys /proc/sys ro,nosuid,nodev,noexec,relatime - proc proc rw
28 20 0:45 / /dev rw,nosuid,nodev,relatime - tmpfs tmpfs rw
29 28 0:5 /null /dev/null rw,nosuid,relatime - devtmpfs devtmpfs rw
30 28 0:5 /zero /dev/zero rw,nosuid,relatime - devtmpfs devtmpfs rw
31 28 0:5 /full /dev/full rw,nosuid,relatime - devtmpfs devtmpfs rw
32 28 0:5 /random /dev/random rw,nosuid,relatime - devtmpfs devtmpfs rw
33 28 0:5 /urandom /dev/urandom rw,nosuid,relatime - devtmpfs devtmpfs rw
34 28 0:5 /tty /dev/tty rw,nosuid,relatime - devtmpfs devtmpfs rw
35 28 0:46 / /dev/pts rw,nosuid,noexec,relatime - devpts devpts rw,mode=620,ptmxmode=666
"""
    propagation = propagation or {}
    records = []
    for line in lines.splitlines():
        fields = propagation.get(line.split()[4])
        if fields:
            line = line.replace(" - ", f" {fields} - ", 1)
        records.append(line)
    return "\n".join(records)


def response(status, data=None, cache=False):
    headers = Message()
    if cache:
        headers["Cache-Control"] = "no-store"
    return status, headers, b"Forbidden" if data is None else json.dumps(data).encode()


class SupervisorTests(unittest.TestCase):
    def test_mount_probe_accepts_private_and_receive_only_mounts(self):
        for propagation in ({}, HOST_PROPAGATION):
            with self.subTest(propagation=propagation):
                mounts = supervisor.assess_mounts(mountinfo(propagation))
                self.assertEqual({path: item["propagation"] for path, item in mounts.items()},
                                 {path: propagation.get(path, "").split() for path in mounts})

    def test_mount_probe_rejects_propagation_outside_host_bind_allowlist(self):
        for path, fields in (
                ("/work", "master:2"), ("/proc/sys", "master:2 propagate_from:1"),
                ("/usr", "shared:6 master:1"), ("/dev/null", "unbindable"),
                ("/", "shared:6"), ("/st", "propagate_from:1"),
        ):
            with self.subTest(path=path, fields=fields), self.assertRaisesRegex(
                    supervisor.CheckFailed, "unexpected mount propagation"):
                supervisor.assess_mounts(mountinfo({path: fields}))

    def test_mount_probe_rejects_changes_to_fixed_profile(self):
        valid = mountinfo(HOST_PROPAGATION)
        for label, invalid in (
                ("unexpected", valid + "\n60 22 259:4 / /st/sub rw,nosuid,nodev - ext4 /dev/extra rw"),
                ("stacked", valid + "\n60 22 259:4 / /st ro,nosuid,nodev - ext4 /dev/extra rw"),
                ("writable usr", valid.replace("/usr ro", "/usr rw")),
                ("writable stage", valid.replace("/st ro", "/st rw")),
                ("tmpfs size", valid.replace("size=2097152k", "size=1024k")),
                ("wrong backing", valid.replace("- devtmpfs devtmpfs", "- ext4 /dev/mock", 1)),
                ("writable proc cover", valid.replace("/proc/sys ro", "/proc/sys rw")),
        ):
            with self.subTest(label=label), self.assertRaises(supervisor.CheckFailed):
                supervisor.assess_mounts(invalid)

    def test_boundary_requires_exact_bubblewrap_environment(self):
        probe = {
            "namespaces": {name: f"{name}:[1]" for name in supervisor.NAMESPACES},
            "stage": [1, 4], "usr": [1, 5], "supervisorSha256": "script",
            "canary": "/synthetic/run/boundary-canary.txt",
        }
        namespaces = {name: f"{name}:[2]" for name in supervisor.NAMESPACES}
        ns_paths = {f"/proc/self/ns/{name}": value for name, value in namespaces.items()}
        env = launcher.ENV | {"PWD": "/work"}
        with (patch.object(supervisor.os, "readlink", side_effect=ns_paths.__getitem__),
              patch.object(supervisor.Path, "read_text", return_value=mountinfo(HOST_PROPAGATION)),
              patch.object(supervisor, "process_scope"),
              patch.object(supervisor, "check_descriptors"),
              patch.object(supervisor, "check_privileges"),
              patch.object(supervisor, "check_layout"),
              patch.object(supervisor, "check_filesystem"),
              patch.object(supervisor, "check_loopback")):
            with patch.dict(os.environ, env, clear=True), redirect_stdout(io.StringIO()) as output:
                supervisor.check_boundary(probe)
            event = json.loads(output.getvalue())
            self.assertEqual(event["event"], "boundary")
            self.assertEqual(event["namespaces"], namespaces)
            self.assertEqual(event["mounts"]["/st"]["propagation"], ["master:3", "propagate_from:1"])
            self.assertEqual(event["mounts"]["/work"]["propagation"], [])

            for invalid in (launcher.ENV, env | {"PWD": "/st"}, env | {"EXTRA": "1"}):
                with (self.subTest(pwd=invalid.get("PWD"), extra="EXTRA" in invalid),
                      patch.dict(os.environ, invalid, clear=True),
                      self.assertRaisesRegex(supervisor.CheckFailed, "environment differs")):
                    supervisor.check_boundary(probe)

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
