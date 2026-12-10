"""Boundary and HTTP interpretation tests using fabricated observations."""

from contextlib import redirect_stdout
from email.message import Message
import io
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import time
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

    def _wait_log_length(self, log, target):
        deadline = time.monotonic() + 2
        while log.length < target and time.monotonic() < deadline:
            time.sleep(0.001)
        self.assertGreaterEqual(log.length, target)

    def _run_log(self, chunks, *, stop_after=None):
        read_fd, write_fd = os.pipe()
        pipe = os.fdopen(read_fd, "rb")
        log = supervisor.ServerLog(pipe)
        try:
            for index, chunk in enumerate(chunks):
                os.write(write_fd, chunk)
                if stop_after == index:
                    # Wait until the reader thread drains the startup bytes before stopping capture.
                    expected = sum(len(item) for item in chunks[:index + 1])
                    self._wait_log_length(log, expected)
                    log.stop_startup_capture()
        finally:
            os.close(write_fd)
            log.reader.join(timeout=5)
            pipe.close()
        self.assertFalse(log.reader.is_alive())
        return log

    def test_distinct_startup_failures_produce_distinct_diagnostics(self):
        erofs_payload = (
            b"Node version: v24.22.3.\nUsing config path: /work/config/single.yaml\n"
            b"Error: EROFS: read-only file system, open '/st/public/test.tmp'\n"
            b"    at Object.openSync (node:fs:561:18)\n"
        )
        eacces_payload = (
            b"Node version: v24.22.3.\nUsing config path: /work/config/single.yaml\n"
            b"Error: EACCES: permission denied, mkdir '/st/cache/dir'\n"
            b"    at Object.mkdirSync (node:fs:1395:26)\n"
        )
        erofs_log = self._run_log([erofs_payload])
        eacces_log = self._run_log([eacces_payload])

        self.assertEqual(erofs_log.failure, "SillyTavern reported a startup, plugin or filesystem error")
        self.assertEqual(eacces_log.failure, "SillyTavern reported a startup, plugin or filesystem error")
        erofs_diag = erofs_log.diagnostics()
        eacces_diag = eacces_log.diagnostics()

        self.assertEqual(erofs_diag["matchedMarker"], "erofs")
        self.assertEqual(eacces_diag["matchedMarker"], "eacces")
        self.assertEqual(erofs_diag["totalBytes"], len(erofs_payload))
        self.assertEqual(eacces_diag["totalBytes"], len(eacces_payload))
        self.assertFalse(erofs_diag["excerptOmitted"])
        self.assertFalse(erofs_diag["logLimitExceeded"])
        self.assertIn("/st/public/test.tmp", erofs_diag["matchContext"])
        self.assertIn("openSync (node:fs:561:18)", erofs_diag["matchContext"])
        self.assertIn("/st/cache/dir", eacces_diag["matchContext"])
        self.assertIn("mkdirSync (node:fs:1395:26)", eacces_diag["matchContext"])
        self.assertNotEqual(erofs_diag["matchContext"], eacces_diag["matchContext"])

    def test_marker_crossing_read_boundaries_preserves_context(self):
        prefix = b"boot-line-before\n" * 10
        marker_part1 = b"A critical er"
        marker_part2 = b"ror has occurred while starting the server:\n"
        stack = b"Error: EROFS: read-only file system, open '/st/split.tmp'\n    at start (/st/server.js:16:5)\n"
        read_fd, write_fd = os.pipe()
        pipe = os.fdopen(read_fd, "rb")
        log = supervisor.ServerLog(pipe)
        try:
            target = 0
            for chunk in (prefix, marker_part1, marker_part2, stack):
                os.write(write_fd, chunk)
                target += len(chunk)
                self._wait_log_length(log, target)
        finally:
            os.close(write_fd)
            log.reader.join(timeout=5)
            pipe.close()

        diag = log.diagnostics()
        self.assertEqual(log.failure, "SillyTavern reported a startup, plugin or filesystem error")
        self.assertEqual(diag["matchedMarker"], "a critical error has occurred")
        self.assertEqual(diag["matchedOffset"], len(prefix))
        self.assertIn("boot-line-before", diag["matchContext"])
        self.assertIn("A critical error has occurred while starting the server:", diag["matchContext"])
        self.assertIn("/st/split.tmp", diag["matchContext"])
        self.assertIn("at start (/st/server.js:16:5)", diag["matchContext"])

    def test_bounded_capture_distinguishes_omission_from_log_limit(self):
        self.assertEqual(supervisor.LOG_LIMIT, 8 * 1024**2)
        head_banner = b"START-BANNER\n"
        middle_pad = b"m" * 6000 + b"\n"
        error_block = b"Error: EROFS: read-only file system, open '/st/mid.tmp'\n    at fn (/st/src/a.js:10:2)\n"
        tail_pad = b"t" * 6000 + b"\nEND-BANNER\n"
        log = self._run_log([head_banner, middle_pad, error_block, tail_pad])
        diag = log.diagnostics()

        self.assertEqual(diag["totalBytes"], len(head_banner) + len(middle_pad) + len(error_block) + len(tail_pad))
        self.assertTrue(diag["excerptOmitted"])
        self.assertFalse(diag["logLimitExceeded"])
        self.assertEqual(log.failure, "SillyTavern reported a startup, plugin or filesystem error")
        self.assertEqual(diag["matchedMarker"], "erofs")
        self.assertTrue(diag["head"].startswith("START-BANNER\n"))
        self.assertIn("/st/mid.tmp", diag["matchContext"])
        self.assertTrue(diag["tail"].endswith("END-BANNER\n"))
        self.assertLessEqual(len(log._head), supervisor.DIAG_HEAD_LIMIT)
        self.assertLessEqual(len(log._tail), supervisor.DIAG_TAIL_LIMIT)
        self.assertLessEqual(len(log._match_context), supervisor.DIAG_MATCH_BEFORE + supervisor.DIAG_MATCH_AFTER)

        # Oversized log exceeding LOG_LIMIT fails closed with logLimitExceeded=True while staying bounded.
        with patch.object(supervisor, "LOG_LIMIT", 4096):
            over_log = self._run_log([b"a" * 3000, b"b" * 3000])
            over_diag = over_log.diagnostics()
        self.assertEqual(over_log.failure, "SillyTavern log limit exceeded")
        self.assertTrue(over_diag["logLimitExceeded"])
        self.assertTrue(over_diag["excerptOmitted"])
        self.assertEqual(over_diag["totalBytes"], 6000)
        self.assertEqual(over_diag["logLimitBytes"], 4096)
        self.assertLessEqual(len(over_log._head), supervisor.DIAG_HEAD_LIMIT)
        self.assertLessEqual(len(over_log._tail), supervisor.DIAG_TAIL_LIMIT)

        # Adversarial escape-heavy UTF-8 stays strictly bounded after JSON serialization.
        adversarial = ('"' + "\u2603\\").encode("utf-8") * 2000
        adv_log = self._run_log([b"Error: EROFS ", adversarial])
        adv_diag = adv_log.diagnostics()
        encoded = json.dumps({"event": "failure", "phase": "disabled", "reason": "x", "diagnostics": adv_diag})
        self.assertLess(len(encoded.encode("ascii")), 16 * 1024)
        self.assertTrue(adv_diag["excerptOmitted"])

    def test_no_export_of_post_startup_http_logs_or_sensitive_startup_values(self):
        # 1. Post-startup capture cutoff excludes HTTP-phase logs even if a post-startup marker fires.
        startup_bytes = b"SillyTavern 1.17.0\nSillyTavern is listening on IPv4: 127.0.0.1:18765\n"
        http_bytes = (
            b"POST /api/users/login body={\"handle\":\"default-user\",\"secret\":\"http-body-secret\"}\n"
            b"Cookie: session-deadbeef=cookieval999\n"
            b"X-CSRF-Token: csrftoken0123456789abcdef\n"
            b"Error: EROFS during post-startup HTTP handling\n"
        )
        log = self._run_log([startup_bytes, http_bytes], stop_after=0)
        diag = log.diagnostics()
        dumped = json.dumps(diag)
        self.assertTrue(diag["startupCaptureStopped"])
        self.assertEqual(diag["matchedMarker"], "erofs")
        self.assertEqual(diag["head"], "")
        self.assertEqual(diag["tail"], "")
        self.assertIsNone(diag["matchContext"])
        self.assertTrue(diag["excerptOmitted"])
        for forbidden in ("http-body-secret", "cookieval999", "csrftoken0123456789abcdef", "POST /api/users/login"):
            self.assertNotIn(forbidden, dumped)

        # 2. Sensitive startup values are redacted while diagnostic paths and stack frames remain readable.
        sensitive_startup = (
            b"\x1b[31mError: EROFS: read-only file system, open '/work/data/single/cookie-secret.txt'\x1b[0m\n"
            b"    at getCookieSecret (/st/src/users.js:596:5)\n"
            b"[Request Proxy] Proxy URL is used: http://alice:hunter2@proxy.local:8080/path\n"
            b"Redirecting SILLYTAVERN_COOKIESECRET=raw-env-secret -> SILLYTAVERN_COOKIESECRET=raw-env-secret\n"
            b"Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.payload.sig\n"
            b"Set-Cookie: session-1234abcd=topsecretcookie; HttpOnly\n"
            b"'x-csrf-token': 'csrf-secret-value-1234567890'\n"
            b"config: { cookieSecret: 'cs-val-999', password: \"pw-secret\", api_key_openai: 'sk-abcdef0123456789abcdef' }\n"
            b"-----BEGIN PRIVATE KEY-----\nMIIEvQIBADANBgkqhkiG9w0BAQEFAASCBKcwggSj\n-----END PRIVATE KEY-----\n"
        )
        redacted_log = self._run_log([sensitive_startup])
        redacted_diag = redacted_log.diagnostics()
        redacted_dump = json.dumps(redacted_diag)
        self.assertIn("/work/data/single/cookie-secret.txt", redacted_diag["matchContext"])
        self.assertIn("/st/src/users.js:596:5", redacted_diag["matchContext"])
        self.assertIn("http://[REDACTED]@proxy.local:8080/path", redacted_diag["matchContext"])
        for secret in (
            "hunter2",
            "raw-env-secret",
            "eyJhbGciOiJIUzI1NiJ9",
            "topsecretcookie",
            "csrf-secret-value-1234567890",
            "cs-val-999",
            "pw-secret",
            "sk-abcdef0123456789abcdef",
            "MIIEvQIBADANBgkqhkiG9w0BAQEFAASCBKcwggSj",
        ):
            self.assertNotIn(secret, redacted_dump)

    def _fake_process(self, *, initial_output=b"", already_exited=None, term_exit=0, stall=False):
        read_fd, write_fd = os.pipe()
        stdout = os.fdopen(read_fd, "rb")
        if initial_output:
            os.write(write_fd, initial_output)
        closed = False

        def close_write():
            nonlocal closed
            if not closed:
                closed = True
                os.close(write_fd)

        if already_exited is not None:
            close_write()

        proc = Mock(pid=4242, stdout=stdout)
        state = {"code": already_exited}
        proc.poll.side_effect = lambda: state["code"]

        def terminate():
            if not stall:
                state["code"] = term_exit
                close_write()

        def wait(timeout=None):
            if state["code"] is not None:
                return state["code"]
            if stall:
                raise subprocess.TimeoutExpired("synthetic", timeout)
            return state["code"]

        def force_kill(_pid, _sig):
            state["code"] = -9
            close_write()

        proc.terminate.side_effect = terminate
        proc.wait.side_effect = wait
        return proc, write_fd, close_write, force_kill

    def test_startup_failure_followed_by_independent_successful_cleanup(self):
        payload = (
            b"Node version: v24.22.3.\n"
            b"Error: EROFS: read-only file system, open '/st/ro-probe'\n"
            b"    at openSync (node:fs:561:18)\n"
        )
        proc, _wfd, close_write, _kill = self._fake_process(initial_output=payload, already_exited=1)
        try:
            with (patch.object(supervisor, "process_scope") as scope,
                  patch.object(supervisor, "port_released") as port,
                  patch.object(supervisor, "check_descriptors"),
                  patch.object(supervisor, "listeners", return_value=set()),
                  patch.object(supervisor.subprocess, "Popen", return_value=proc)):
                with self.assertRaises(supervisor.CheckFailed) as raised:
                    with supervisor.server(Path("/work/data/single"), Path("/work/config/single.yaml"), False):
                        self.fail("body must not run after startup failure")
        finally:
            close_write()

        self.assertEqual(str(raised.exception), "SillyTavern reported a startup, plugin or filesystem error")
        # Both pre-spawn and post-failure independent cleanup checks executed despite log.check() failure.
        self.assertEqual(scope.call_count, 2)
        self.assertEqual(port.call_count, 2)

        diag = raised.exception.details["diagnostics"]
        lifecycle = raised.exception.details["lifecycle"]
        self.assertEqual(diag["matchedMarker"], "erofs")
        self.assertIn("/st/ro-probe", diag["matchContext"])
        self.assertEqual(lifecycle, {
            "alreadyExited": True,
            "sigtermSent": False,
            "forcedKill": False,
            "exitCode": 1,
            "gracefulShutdown": False,
            "logReaderClosed": True,
            "pipeClosed": True,
            "portReleased": True,
            "processScopeClean": True,
            "cleanupOk": True,
            "cleanupFailures": [],
        })

    def test_cleanup_failure_is_observed_while_preserving_primary_failure(self):
        payload = b"Error: EACCES: permission denied, open '/st/restricted'\n"
        proc, _wfd, close_write, force_kill = self._fake_process(initial_output=payload, stall=True)
        port_calls = [None, supervisor.CheckFailed("SillyTavern port was not released")]
        scope_calls = [None, OSError(13, "proc unreadable")]
        try:
            with (patch.object(supervisor, "process_scope", side_effect=scope_calls) as scope,
                  patch.object(supervisor, "port_released", side_effect=port_calls) as port,
                  patch.object(supervisor, "check_descriptors"),
                  patch.object(supervisor, "listeners", return_value=set()),
                  patch.object(supervisor.os, "killpg", side_effect=force_kill) as killpg,
                  patch.object(supervisor.subprocess, "Popen", return_value=proc)):
                with self.assertRaises(supervisor.CheckFailed) as raised:
                    with supervisor.server(Path("/work/data/single"), Path("/work/config/single.yaml"), False):
                        self.fail("body must not run after startup failure")
        finally:
            close_write()

        # Primary failure is preserved intact.
        self.assertEqual(str(raised.exception), "SillyTavern reported a startup, plugin or filesystem error")
        self.assertEqual(raised.exception.details["diagnostics"]["matchedMarker"], "eacces")
        self.assertIn("/st/restricted", raised.exception.details["diagnostics"]["matchContext"])
        killpg.assert_called_once_with(4242, supervisor.signal.SIGKILL)
        self.assertEqual(port.call_count, 2)
        self.assertEqual(scope.call_count, 2)

        lifecycle = raised.exception.details["lifecycle"]
        self.assertFalse(lifecycle["alreadyExited"])
        self.assertTrue(lifecycle["sigtermSent"])
        self.assertTrue(lifecycle["forcedKill"])
        self.assertEqual(lifecycle["exitCode"], -9)
        self.assertFalse(lifecycle["gracefulShutdown"])
        self.assertTrue(lifecycle["logReaderClosed"])
        self.assertTrue(lifecycle["pipeClosed"])
        self.assertFalse(lifecycle["portReleased"])
        self.assertIsNone(lifecycle["processScopeClean"])
        self.assertFalse(lifecycle["cleanupOk"])
        self.assertEqual(lifecycle["cleanupFailures"], [
            "SillyTavern required forced termination (SIGKILL)",
            "SillyTavern port was not released",
            "process-scope check could not be performed (errno=13)",
        ])

    def test_normal_lifecycle_requirements_remain_strict(self):
        # 1. Healthy startup, pre-HTTP capture cutoff, clean SIGTERM exit 0 -> succeeds cleanly.
        proc, wfd, close_write, _kill = self._fake_process(initial_output=b"SillyTavern listening\n", term_exit=0)
        try:
            with (patch.object(supervisor, "process_scope"),
                  patch.object(supervisor, "port_released"),
                  patch.object(supervisor, "check_descriptors"),
                  patch.object(supervisor, "wait_ready"),
                  patch.object(supervisor.subprocess, "Popen", return_value=proc)):
                with supervisor.server(Path("/work/data/single"), Path("/work/config/single.yaml"), True):
                    os.write(wfd, b"POST /api/plugins/chromatic-hub/v1/resolve Cookie: session-12345678=abc\n")
        finally:
            close_write()
        proc.terminate.assert_called_once()

        # 2. Already-exited process (even exit 0) is rejected as non-graceful on a normal run.
        exited_proc, _wfd2, close_write2, _kill2 = self._fake_process(already_exited=0)
        try:
            with (patch.object(supervisor, "process_scope"),
                  patch.object(supervisor, "port_released"),
                  patch.object(supervisor, "check_descriptors"),
                  patch.object(supervisor, "wait_ready"),
                  patch.object(supervisor.subprocess, "Popen", return_value=exited_proc)):
                with self.assertRaisesRegex(supervisor.CheckFailed, "did not exit gracefully") as raised:
                    with supervisor.server(Path("/work/data/single"), Path("/work/config/single.yaml"), False):
                        pass
        finally:
            close_write2()
        self.assertTrue(raised.exception.details["lifecycle"]["alreadyExited"])
        self.assertFalse(raised.exception.details["lifecycle"]["gracefulShutdown"])

        # 3. Forcibly killed process is rejected as non-graceful on a normal run.
        stalled_proc, _wfd3, close_write3, force_kill3 = self._fake_process(stall=True)
        try:
            with (patch.object(supervisor, "process_scope"),
                  patch.object(supervisor, "port_released"),
                  patch.object(supervisor, "check_descriptors"),
                  patch.object(supervisor, "wait_ready"),
                  patch.object(supervisor.os, "killpg", side_effect=force_kill3),
                  patch.object(supervisor.subprocess, "Popen", return_value=stalled_proc)):
                with self.assertRaisesRegex(supervisor.CheckFailed, "did not exit gracefully") as raised2:
                    with supervisor.server(Path("/work/data/single"), Path("/work/config/single.yaml"), False):
                        pass
        finally:
            close_write3()
        self.assertTrue(raised2.exception.details["lifecycle"]["forcedKill"])
        self.assertFalse(raised2.exception.details["lifecycle"]["gracefulShutdown"])

        # 4. Post-startup HTTP failure exports lifecycle but no HTTP log text.
        http_proc, wfd4, close_write4, _kill4 = self._fake_process(initial_output=b"ready\n", term_exit=0)
        try:
            with (patch.object(supervisor, "process_scope"),
                  patch.object(supervisor, "port_released"),
                  patch.object(supervisor, "check_descriptors"),
                  patch.object(supervisor, "wait_ready"),
                  patch.object(supervisor.subprocess, "Popen", return_value=http_proc)):
                with self.assertRaises(supervisor.CheckFailed) as raised3:
                    with supervisor.server(Path("/work/data/single"), Path("/work/config/single.yaml"), True):
                        os.write(wfd4, b"HTTP secret body X-CSRF-Token: live-token-99999999 EROFS\n")
                        raise supervisor.CheckFailed("enabled resolve returned HTTP 500, expected 200")
        finally:
            close_write4()
        self.assertEqual(str(raised3.exception), "enabled resolve returned HTTP 500, expected 200")
        self.assertNotIn("live-token-99999999", json.dumps(raised3.exception.details))
        self.assertTrue(raised3.exception.details["lifecycle"]["gracefulShutdown"])

        # 5. Post-startup log marker after HTTP fails closed without exporting HTTP text and still observes cleanup.
        post_proc, wfd5, close_write5, _kill5 = self._fake_process(initial_output=b"ready\n", term_exit=0)
        try:
            with (patch.object(supervisor, "process_scope") as scope5,
                  patch.object(supervisor, "port_released") as port5,
                  patch.object(supervisor, "check_descriptors"),
                  patch.object(supervisor, "wait_ready"),
                  patch.object(supervisor.subprocess, "Popen", return_value=post_proc)):
                with self.assertRaisesRegex(supervisor.CheckFailed, "startup, plugin or filesystem error") as raised4:
                    with supervisor.server(Path("/work/data/single"), Path("/work/config/single.yaml"), True):
                        os.write(wfd5, b"Cookie: session-abcdef01=httpsecret EROFS post-startup\n")
        finally:
            close_write5()
        self.assertEqual(scope5.call_count, 2)
        self.assertEqual(port5.call_count, 2)
        self.assertTrue(raised4.exception.details["lifecycle"]["gracefulShutdown"])
        self.assertTrue(raised4.exception.details["lifecycle"]["cleanupOk"])
        post_diag = raised4.exception.details["diagnostics"]
        self.assertTrue(post_diag["startupCaptureStopped"])
        self.assertEqual(post_diag["matchedMarker"], "erofs")
        self.assertEqual(post_diag["head"], "")
        self.assertEqual(post_diag["tail"], "")
        self.assertIsNone(post_diag["matchContext"])
        self.assertNotIn("httpsecret", json.dumps(post_diag))

        # 6. Normal run with port-release failure still fails and still observes process scope.
        port_proc, _wfd6, close_write6, _kill6 = self._fake_process(initial_output=b"ready\n", term_exit=0)
        try:
            with (patch.object(supervisor, "process_scope") as scope6,
                  patch.object(supervisor, "port_released",
                               side_effect=[None, supervisor.CheckFailed("SillyTavern port was not released")]),
                  patch.object(supervisor, "check_descriptors"),
                  patch.object(supervisor, "wait_ready"),
                  patch.object(supervisor.subprocess, "Popen", return_value=port_proc)):
                with self.assertRaisesRegex(supervisor.CheckFailed, "port was not released") as raised5:
                    with supervisor.server(Path("/work/data/single"), Path("/work/config/single.yaml"), False):
                        pass
        finally:
            close_write6()
        self.assertEqual(scope6.call_count, 2)
        self.assertFalse(raised5.exception.details["lifecycle"]["portReleased"])
        self.assertTrue(raised5.exception.details["lifecycle"]["processScopeClean"])

    def test_main_emits_structured_failure_with_diagnostics_and_lifecycle(self):
        payload = b"Error: EROFS: read-only file system, open '/st/main-test'\n"
        proc, _wfd, close_write, _kill = self._fake_process(initial_output=payload, already_exited=1)
        roots = {"single": (Path("/work/data/single"), Path("/work/config/single.yaml")),
                 "multi": (Path("/work/data/multi"), Path("/work/config/multi.yaml"))}
        try:
            with (patch.object(supervisor, "check_boundary"),
                  patch.object(supervisor, "verify_node"),
                  patch.object(supervisor, "prepare_roots", return_value=roots),
                  patch.object(supervisor, "check_integrity"),
                  patch.object(supervisor, "process_scope"),
                  patch.object(supervisor, "port_released"),
                  patch.object(supervisor, "check_descriptors"),
                  patch.object(supervisor, "listeners", return_value=set()),
                  patch.object(supervisor.subprocess, "Popen", return_value=proc),
                  redirect_stdout(io.StringIO()) as out):
                code = supervisor.main({"nodeSha256": "node"})
        finally:
            close_write()

        self.assertEqual(code, 1)
        lines = [json.loads(line) for line in out.getvalue().splitlines()]
        self.assertEqual(len(lines), 1)
        event = lines[0]
        self.assertEqual(event["event"], "failure")
        self.assertEqual(event["phase"], "disabled")
        self.assertEqual(event["reason"], "SillyTavern reported a startup, plugin or filesystem error")
        self.assertEqual(event["diagnostics"]["matchedMarker"], "erofs")
        self.assertIn("/st/main-test", event["diagnostics"]["matchContext"])
        self.assertTrue(event["lifecycle"]["cleanupOk"])
        self.assertTrue(event["lifecycle"]["alreadyExited"])
        self.assertFalse(event["lifecycle"]["gracefulShutdown"])

    def test_n02_a1_enable_access_log_and_embedded_identifiers_do_not_match(self):
        n02_a1_startup = (
            b"Node version: v24.22.3. Running in undefined environment. Server directory: /st\n"
            b"Using config path: /work/config/single.yaml\n"
            b"Adding missing config values to config.yaml: [\n"
            b"  'securityOverride',\n"
            b"  'logging.enableAccessLog',\n"
            b"  'logging.minLogLevel'\n"
            b"]\n"
            b"custom_eacces_flag=1 EACCES2 preEROFS erofs_ok enospcHandler\n"
        )
        log = self._run_log([n02_a1_startup])
        self.assertIsNone(log.failure)
        diag = log.diagnostics()
        self.assertIsNone(diag["matchedMarker"])
        self.assertIsNone(diag["matchedOffset"])
        self.assertIsNone(diag["matchContext"])
        self.assertEqual(diag["totalBytes"], len(n02_a1_startup))

    def test_standalone_and_mixed_case_filesystem_error_tokens_match(self):
        cases = (
            (b"Error: EACCES: permission denied, open '/st/x'\n", "eacces", 7),
            (b"code: 'ErOfS', syscall: 'mkdir'\n", "erofs", 7),
            (b"disk [eNoSpC] writing cache\n", "enospc", 6),
        )
        for payload, expected_marker, expected_offset in cases:
            with self.subTest(marker=expected_marker):
                log = self._run_log([payload])
                self.assertEqual(log.failure, "SillyTavern reported a startup, plugin or filesystem error")
                diag = log.diagnostics()
                self.assertEqual(diag["matchedMarker"], expected_marker)
                self.assertEqual(diag["matchedOffset"], expected_offset)
                self.assertIn(expected_marker, diag["matchContext"].lower())

    def test_streaming_token_boundaries_defer_until_right_boundary_or_eof(self):
        # 1. Cross-chunk false positive: candidate ending at chunk boundary followed by ident char in next chunk.
        read_fd, write_fd = os.pipe()
        pipe = os.fdopen(read_fd, "rb")
        log = supervisor.ServerLog(pipe)
        try:
            target = 0
            for chunk in (b"prefix EACCES", b"sLog\n", b"logging.enabl", b"eAcce", b"s", b"sLog\n"):
                os.write(write_fd, chunk)
                target += len(chunk)
                self._wait_log_length(log, target)
                self.assertIsNone(log.current_failure())
            # Also verify left-boundary ident preservation when scan_tail slices off the leading ident byte.
            edge_chunk = b"my_eacces" + b" " * (supervisor.SCAN_TAIL_LIMIT - 6)
            os.write(write_fd, edge_chunk)
            target += len(edge_chunk)
            self._wait_log_length(log, target)
            self.assertIsNone(log.current_failure())
            os.write(write_fd, b"still healthy\n")
            target += len(b"still healthy\n")
            self._wait_log_length(log, target)
            self.assertIsNone(log.current_failure())
        finally:
            os.close(write_fd)
            log.reader.join(timeout=5)
            pipe.close()
        self.assertIsNone(log.failure)

        # 2. Cross-chunk genuine mixed-case match: deferred at chunk boundary, confirmed by non-ident next byte.
        read_fd2, write_fd2 = os.pipe()
        pipe2 = os.fdopen(read_fd2, "rb")
        log2 = supervisor.ServerLog(pipe2)
        try:
            os.write(write_fd2, b"boot: eAc")
            self._wait_log_length(log2, 9)
            self.assertIsNone(log2.current_failure())
            os.write(write_fd2, b"CeS")
            self._wait_log_length(log2, 12)
            # Right boundary not yet known -> must not prematurely fail.
            self.assertIsNone(log2.current_failure())
            os.write(write_fd2, b": permission denied '/st/a'\n")
            self._wait_log_length(log2, 12 + len(b": permission denied '/st/a'\n"))
            self.assertEqual(log2.current_failure(), "SillyTavern reported a startup, plugin or filesystem error")
        finally:
            os.close(write_fd2)
            log2.reader.join(timeout=5)
            pipe2.close()
        diag2 = log2.diagnostics()
        self.assertEqual(diag2["matchedMarker"], "eacces")
        self.assertEqual(diag2["matchedOffset"], 6)
        self.assertIn("boot: eAcCeS: permission denied '/st/a'", diag2["matchContext"])

        # 3. Genuine token ending right at EOF resolves on EOF with exact offset and context.
        read_fd3, write_fd3 = os.pipe()
        pipe3 = os.fdopen(read_fd3, "rb")
        log3 = supervisor.ServerLog(pipe3)
        try:
            os.write(write_fd3, b"fatal EROFS")
            self._wait_log_length(log3, 11)
            self.assertIsNone(log3.current_failure())
        finally:
            os.close(write_fd3)
            log3.reader.join(timeout=5)
            pipe3.close()
        self.assertEqual(log3.failure, "SillyTavern reported a startup, plugin or filesystem error")
        diag3 = log3.diagnostics()
        self.assertEqual(diag3["matchedMarker"], "erofs")
        self.assertEqual(diag3["matchedOffset"], 6)
        self.assertEqual(diag3["matchContext"], "fatal EROFS")

    def test_phrase_markers_remain_active(self):
        for phrase in (
            b"Read-Only File System",
            b"Plugin loading failed.",
            b"A critical error has occurred",
            b"Uncaught exception:",
        ):
            with self.subTest(phrase=phrase):
                log = self._run_log([b"prefix ", phrase, b" detail\n"])
                self.assertEqual(log.failure, "SillyTavern reported a startup, plugin or filesystem error")
                diag = log.diagnostics()
                self.assertEqual(diag["matchedMarker"], phrase.lower().decode("ascii").rstrip(".:"))
                self.assertEqual(diag["matchedOffset"], 7)

    def test_w1_mode_pin_validation_and_unknown_mode_rejection(self):
        self.assertEqual(supervisor.entry_sha_for("read-only"), supervisor.ENTRY_SHA)
        self.assertEqual(supervisor.entry_sha_for("w1"), supervisor.W1_ENTRY_SHA)
        with self.assertRaisesRegex(supervisor.CheckFailed, "unknown qualification mode"):
            supervisor.entry_sha_for("w2")

        with (patch.object(supervisor, "emit") as emit,
              patch.object(supervisor, "check_boundary") as cb,
              patch.object(supervisor, "verify_node") as vn):
            self.assertEqual(supervisor.main({"mode": "invalid", "nodeSha256": "n"}), 1)
        emit.assert_called_once_with("failure", phase="boundary", reason="unknown qualification mode")
        cb.assert_not_called()
        vn.assert_not_called()

    def test_fd_coherent_oracle_validates_modes_links_canonical_json_and_drift(self):
        cid = "11111111-1111-4111-8111-111111111111"
        chid = "22222222-2222-4222-8222-222222222222"
        st = supervisor.make_state(cid, supervisor.W1_AVATAR_SHARED, 2, 1, [
            supervisor.make_char(chid, "Alpha-A", "Desc", ["A1"]),
        ])
        raw = supervisor.canonical_state_bytes(st)

        with TemporaryDirectory() as temp:
            uroot = Path(temp) / "user-a"
            uroot.mkdir(mode=0o700)
            self.assertEqual(supervisor.inspect_sidecar_store(uroot, {}), {})

            hub = uroot / "chromaticHub"
            cards = hub / "cards"
            cdir = cards / cid
            for d in (hub, cards, cdir):
                d.mkdir()
                d.chmod(0o700)
            spath = cdir / "state.json"
            spath.write_bytes(raw)
            spath.chmod(0o600)

            obs = supervisor.inspect_sidecar_store(uroot, {cid: st})
            self.assertEqual(obs[cid]["size"], len(raw))

            # Absent expectation rejects present chromaticHub.
            with self.assertRaisesRegex(supervisor.CheckFailed, "unexpected sidecar dir"):
                supervisor.inspect_sidecar_store(uroot, {})

            # Non-canonical formatting (trailing newline) is rejected.
            spath.write_bytes(raw + b"\n")
            spath.chmod(0o600)
            with self.assertRaisesRegex(supervisor.CheckFailed, "state mismatch"):
                supervisor.inspect_sidecar_store(uroot, {cid: st})
            spath.write_bytes(raw)
            spath.chmod(0o600)

            # Wrong file mode (0644 instead of 0600) and wrong dir mode (0755 instead of 0700) rejected.
            spath.chmod(0o644)
            with self.assertRaisesRegex(supervisor.CheckFailed, "bad file"):
                supervisor.inspect_sidecar_store(uroot, {cid: st})
            spath.chmod(0o600)
            cdir.chmod(0o755)
            with self.assertRaisesRegex(supervisor.CheckFailed, "bad card dir"):
                supervisor.inspect_sidecar_store(uroot, {cid: st})
            cdir.chmod(0o700)

            # Hardlink (nlink > 1) rejected.
            hard = uroot / "hardlink.json"
            os.link(spath, hard)
            with self.assertRaisesRegex(supervisor.CheckFailed, "bad file"):
                supervisor.inspect_sidecar_store(uroot, {cid: st})
            hard.unlink()

            # Symlink rejected via O_NOFOLLOW.
            spath.unlink()
            (uroot / "target.json").write_bytes(raw)
            (uroot / "target.json").chmod(0o600)
            spath.symlink_to(uroot / "target.json")
            with self.assertRaises(OSError):
                supervisor.inspect_sidecar_store(uroot, {cid: st})
            spath.unlink()
            spath.write_bytes(raw)
            spath.chmod(0o600)
            obs = supervisor.inspect_sidecar_store(uroot, {cid: st})

            # Unexpected residue fails when not explicitly allowed, succeeds when expected, fails if altered.
            res_path = cdir / supervisor.W1_RESIDUE_NAME
            res_path.write_bytes(supervisor.W1_RESIDUE_BYTES)
            res_path.chmod(0o600)
            with self.assertRaisesRegex(supervisor.CheckFailed, "bad card dir"):
                supervisor.inspect_sidecar_store(uroot, {cid: st})
            rspec = (cid, supervisor.W1_RESIDUE_NAME, supervisor.W1_RESIDUE_BYTES)
            self.assertEqual(supervisor.inspect_sidecar_store(uroot, {cid: st}, residue=rspec), obs)
            res_path.write_bytes(b"tampered")
            res_path.chmod(0o600)
            with self.assertRaisesRegex(supervisor.CheckFailed, "residue changed"):
                supervisor.inspect_sidecar_store(uroot, {cid: st}, residue=rspec)
            res_path.unlink()

            # Mid-read fstat metadata drift on the same fd is rejected (G6W-R3 / R3-Q2).
            real_fstat = os.fstat
            calls = {"n": 0}

            def drifting_fstat(fd):
                info = real_fstat(fd)
                calls["n"] += 1
                if calls["n"] == 2:
                    return os.stat_result((
                        info.st_mode, info.st_ino + 1, info.st_dev, info.st_nlink,
                        info.st_uid, info.st_gid, info.st_size, info.st_atime, info.st_mtime, info.st_ctime,
                    ))
                return info

            with supervisor.open_dir_nofollow(cdir) as dfd, patch.object(supervisor.os, "fstat", side_effect=drifting_fstat):
                with self.assertRaisesRegex(supervisor.CheckFailed, "file changed"):
                    supervisor.read_regular_coherent(dfd, "state.json", supervisor.STATE_MAX_BYTES, expected_mode=0o600)

    def _make_bundled_fixture(self, base, sprite_count=28):
        content_dir = base / "st-content"
        scaffold_dir = base / "st-scaffold"
        sprites_dir = content_dir / "Seraphina"
        sprites_dir.mkdir(parents=True)
        scaffold_dir.mkdir(parents=True)
        (scaffold_dir / "README.md").write_text("scaffold readme", encoding="utf-8")
        sera = b"synthetic-bundled-seraphina-bytes"
        (content_dir / "default_Seraphina.png").write_bytes(sera)
        (content_dir / "default_Seraphina.png").chmod(0o644)
        sprites_dir.chmod(0o755)
        sprites = {}
        for i in range(1, sprite_count + 1):
            name = f"sprite_{i:02d}.png"
            raw = f"synthetic-seraphina-sprite-{i:02d}".encode("ascii")
            p = sprites_dir / name
            p.write_bytes(raw)
            p.chmod(0o644)
            sprites[name] = raw
        (content_dir / "index.json").write_text(json.dumps([
            {"type": "settings", "filename": "settings.json"},
            {"type": "character", "filename": "default_Seraphina.png"},
            {"type": "sprites", "filename": "Seraphina"},
        ]), encoding="utf-8")
        expected = {
            "default_Seraphina.png": launcher.sha(sera),
            "Seraphina": {name: launcher.sha(raw) for name, raw in sprites.items()},
        }
        return content_dir, scaffold_dir, sera, sprites, expected

    def test_load_bundled_characters_handles_types_and_rejects_traversal(self):
        with TemporaryDirectory() as temp:
            base = Path(temp)
            cdir, sdir, sera, sprites, expected = self._make_bundled_fixture(base, sprite_count=28)
            bundled = supervisor.load_bundled_characters(cdir, sdir)
            self.assertEqual(bundled, expected)

            # Inspecting a user characters dir with ordinary 0755/0644 upstream permissions alongside 0600 synthetic PNGs passes.
            uroot = base / "user-b"
            bchars = uroot / "characters"
            (bchars / "Seraphina").mkdir(parents=True)
            (bchars / "Seraphina").chmod(0o755)
            (bchars / "default_Seraphina.png").write_bytes(sera)
            (bchars / "default_Seraphina.png").chmod(0o644)
            for name, raw in sprites.items():
                p = bchars / "Seraphina" / name
                p.write_bytes(raw)
                p.chmod(0o644)
            (bchars / supervisor.W1_AVATAR_SHARED).write_bytes(supervisor.PNG)
            (bchars / supervisor.W1_AVATAR_SHARED).chmod(0o600)
            full_expected = {**expected, supervisor.W1_AVATAR_SHARED: supervisor.PNG_SHA}
            self.assertEqual(supervisor.inspect_characters_dir(uroot, full_expected), full_expected)

            # Missing sprite rejected.
            (bchars / "Seraphina" / "sprite_28.png").unlink()
            with self.assertRaisesRegex(supervisor.CheckFailed, "sprites inventory differs"):
                supervisor.inspect_characters_dir(uroot, full_expected)
            (bchars / "Seraphina" / "sprite_28.png").write_bytes(sprites["sprite_28.png"])

            # Altered sprite bytes rejected.
            (bchars / "Seraphina" / "sprite_01.png").write_bytes(b"corrupted-sprite")
            with self.assertRaisesRegex(supervisor.CheckFailed, "sprite changed"):
                supervisor.inspect_characters_dir(uroot, full_expected)
            (bchars / "Seraphina" / "sprite_01.png").write_bytes(sprites["sprite_01.png"])

            # Unexpected extra sprite file rejected.
            extra = bchars / "Seraphina" / "extra.png"
            extra.write_bytes(b"extra")
            with self.assertRaisesRegex(supervisor.CheckFailed, "sprites inventory differs"):
                supervisor.inspect_characters_dir(uroot, full_expected)
            extra.unlink()

            # Unexpected top-level entry in characters dir rejected.
            stray = bchars / "unexpected.png"
            stray.write_bytes(b"stray")
            with self.assertRaisesRegex(supervisor.CheckFailed, "characters inventory differs"):
                supervisor.inspect_characters_dir(uroot, full_expected)
            stray.unlink()

            # Symlink replacing a sprite rejected via O_NOFOLLOW.
            (bchars / "Seraphina" / "sprite_02.png").unlink()
            (bchars / "Seraphina" / "sprite_02.png").symlink_to(bchars / "Seraphina" / "sprite_01.png")
            with self.assertRaises(OSError):
                supervisor.inspect_characters_dir(uroot, full_expected)
            (bchars / "Seraphina" / "sprite_02.png").unlink()
            (bchars / "Seraphina" / "sprite_02.png").write_bytes(sprites["sprite_02.png"])

            # Unexpected nested subdir inside sprites rejected in both load and inspect.
            (bchars / "Seraphina" / "nested").mkdir()
            with self.assertRaisesRegex(supervisor.CheckFailed, "sprites inventory differs"):
                supervisor.inspect_characters_dir(uroot, full_expected)
            (bchars / "Seraphina" / "nested").rmdir()

            # Loader rejects unexpected scaffold/index.json, traversal, nested subdir, symlink, hardlink and incomplete index.
            (sdir / "index.json").write_text("[]", encoding="utf-8")
            with self.assertRaisesRegex(supervisor.CheckFailed, "scaffold"):
                supervisor.load_bundled_characters(cdir, sdir)
            (sdir / "index.json").unlink()

            (cdir / "Seraphina" / "nested").mkdir()
            with self.assertRaisesRegex(supervisor.CheckFailed, "bad file"):
                supervisor.load_bundled_characters(cdir, sdir)
            (cdir / "Seraphina" / "nested").rmdir()

            hard = base / "hard.png"
            os.link(cdir / "Seraphina" / "sprite_01.png", hard)
            with self.assertRaisesRegex(supervisor.CheckFailed, "bad file"):
                supervisor.load_bundled_characters(cdir, sdir)
            hard.unlink()

            (cdir / "index.json").write_text(json.dumps([
                {"type": "character", "filename": "../escape.png"},
            ]), encoding="utf-8")
            with self.assertRaisesRegex(supervisor.CheckFailed, "unsafe bundled"):
                supervisor.load_bundled_characters(cdir, sdir)

            (cdir / "index.json").write_text(json.dumps([
                {"type": "character", "filename": "default_Seraphina.png"},
            ]), encoding="utf-8")
            with self.assertRaisesRegex(supervisor.CheckFailed, "incomplete bundled"):
                supervisor.load_bundled_characters(cdir, sdir)

    def _build_fake_st_http(
        self, root, bundled_seraphina_bytes, bundled_sprites=None, *,
        ignore_residue=False, ignore_residue_on_mutate=False, delete_residue=False, delete_residue_on_mutate=False,
    ):
        """Pure-Python simulator for harness wiring and oracle mechanics (NOT native product conformance)."""
        import itertools
        import uuid

        users = {supervisor.USER_A: {"handle": supervisor.USER_A, "admin": True}}
        uuid_seq = itertools.count(1)

        def next_uuid():
            return str(uuid.UUID(int=(0x10000000000040008000000000000000 + next(uuid_seq))))

        def scan_user(handle, *, route):
            uroot = root / handle
            hub = uroot / "chromaticHub"
            cards_dir = hub / "cards"
            if not hub.exists():
                return True, {}
            if not cards_dir.is_dir():
                return False, None
            claims = {}
            for d in sorted(cards_dir.iterdir()):
                if not d.is_dir():
                    return False, None
                entries = sorted(x.name for x in d.iterdir())
                if entries != ["state.json"]:
                    if delete_residue or (delete_residue_on_mutate and route == "mutate"):
                        for x in d.iterdir():
                            if x.name != "state.json":
                                x.unlink()
                    skip_block = ignore_residue or (ignore_residue_on_mutate and route == "mutate")
                    if not skip_block:
                        return False, None
                st = json.loads((d / "state.json").read_text(encoding="utf-8"))
                claims[st["cardId"]] = st
            return True, claims

        def write_state(handle, st):
            uroot = root / handle
            for d in (uroot / "chromaticHub", uroot / "chromaticHub" / "cards",
                      uroot / "chromaticHub" / "cards" / st["cardId"]):
                if not d.exists():
                    d.mkdir(mode=0o700)
                d.chmod(0o700)
            p = uroot / "chromaticHub" / "cards" / st["cardId"] / "state.json"
            p.write_bytes(supervisor.canonical_state_bytes(st))
            p.chmod(0o600)

        def err_resp(status, code, recoverable=False):
            return response(status, {"ok": False, "code": code, "message": code, "recoverable": recoverable}, cache=True)

        class FakeClient:
            def __init__(self):
                self.user = None
                self.token = None

            def obtain_token(self):
                self.token = "tok-" + "a" * 20

            def request(self, path, body=None, *, csrf="valid"):
                if path == "/csrf-token":
                    return response(200, {"token": "tok-" + "a" * 20})
                if csrf != "valid" or not self.token:
                    return response(403)
                if path == "/api/users/login":
                    h = body["handle"]
                    if h not in users:
                        return response(403)
                    self.user = h
                    return response(200, {"handle": h})
                if path == "/api/users/create":
                    if not self.user or not users[self.user]["admin"]:
                        return response(403)
                    h = body["handle"]
                    users[h] = {"handle": h, "admin": bool(body.get("admin"))}
                    bchars = root / h / "characters"
                    bchars.mkdir(parents=True)
                    if bundled_seraphina_bytes is not None:
                        p = bchars / "default_Seraphina.png"
                        p.write_bytes(bundled_seraphina_bytes)
                        p.chmod(0o644)
                    if bundled_sprites:
                        sdir = bchars / "Seraphina"
                        sdir.mkdir(mode=0o755)
                        sdir.chmod(0o755)
                        for sname, sraw in bundled_sprites.items():
                            sp = sdir / sname
                            sp.write_bytes(sraw)
                            sp.chmod(0o644)
                    return response(200, {"handle": h})
                if not self.user:
                    return response(403)

                route = path.removeprefix(supervisor.API)
                ok_scan, claims = scan_user(self.user, route=route)
                if not ok_scan:
                    return err_resp(503, "STORAGE_UNAVAILABLE")
                croot = root / self.user / "characters"

                if route == "resolve":
                    av = body["avatar"]
                    if not (croot / av).is_file():
                        return err_resp(404, "CARD_NOT_FOUND")
                    for st in claims.values():
                        if st["avatar"] == av:
                            return response(200, supervisor.ok_bound(st), cache=True)
                    rec = any(not (croot / st["avatar"]).is_file() for st in claims.values())
                    return response(200, {"ok": True, "value": {
                        "status": "UNBOUND", "avatar": av, "recoveryAvailable": rec}}, cache=True)

                if route == "recovery-candidates":
                    av = body["avatar"]
                    if any(st["avatar"] == av for st in claims.values()):
                        return err_resp(409, "ALREADY_BOUND")
                    cands = [{"avatar": st["avatar"], "cardId": st["cardId"], "storageRevision": st["storageRevision"]}
                             for st in claims.values() if not (croot / st["avatar"]).is_file()]
                    return response(200, {"ok": True, "value": {"candidates": cands}}, cache=True)

                if route == "create":
                    av = body["avatar"]
                    if any(st["avatar"] == av for st in claims.values()):
                        return err_resp(409, "ALREADY_BOUND")
                    st = supervisor.make_state(next_uuid(), av, 1, 0, [])
                    write_state(self.user, st)
                    return response(200, supervisor.ok_bound(st, True), cache=True)

                if route == "mutate":
                    cid = body["cardId"]
                    if cid not in claims or claims[cid]["avatar"] != body["avatar"]:
                        return err_resp(409, "STALE_CARD_LOCATOR")
                    st = claims[cid]
                    if (body["expectedStorageRevision"] != st["storageRevision"]
                            or body["expectedRegistryRevision"] != st["registry"]["revision"]):
                        return err_resp(409, "REVISION_CONFLICT", recoverable=True)
                    cmd = body["command"]
                    chars = [dict(c, aliases=list(c["aliases"])) for c in st["registry"]["characters"]]
                    if cmd["type"] == "add":
                        ci = cmd["character"]
                        chars.append(supervisor.make_char(
                            next_uuid(), ci["name"], ci.get("descriptor", ""), ci.get("aliases", [])))
                        nxt = supervisor.make_state(cid, st["avatar"], st["storageRevision"] + 1,
                                                    st["registry"]["revision"] + 1, chars)
                        write_state(self.user, nxt)
                        return response(200, supervisor.ok_bound(nxt, True), cache=True)
                    if cmd["type"] == "update":
                        ci = cmd["character"]
                        idx = next(i for i, c in enumerate(chars) if c["id"] == ci["id"])
                        cur = chars[idx]
                        upd = supervisor.make_char(cur["id"], ci["name"], ci["descriptor"], ci["aliases"])
                        if upd == cur:
                            return response(200, supervisor.ok_bound(st, False), cache=True)
                        chars[idx] = upd
                        nxt = supervisor.make_state(cid, st["avatar"], st["storageRevision"] + 1,
                                                    st["registry"]["revision"] + 1, chars)
                        write_state(self.user, nxt)
                        return response(200, supervisor.ok_bound(nxt, True), cache=True)

                if route == "clone":
                    src = claims[body["sourceCardId"]]
                    nxt = supervisor.make_state(
                        next_uuid(), body["targetAvatar"], 1, src["registry"]["revision"],
                        [dict(c, aliases=list(c["aliases"])) for c in src["registry"]["characters"]])
                    write_state(self.user, nxt)
                    return response(200, supervisor.ok_bound(nxt, True), cache=True)

                if route == "rebind":
                    st = claims[body["cardId"]]
                    if (croot / body["fromAvatar"]).is_file() and (croot / body["toAvatar"]).is_file():
                        return err_resp(409, "DUPLICATE_NOT_RENAME")
                    nxt = supervisor.make_state(
                        st["cardId"], body["toAvatar"], st["storageRevision"] + 1,
                        st["registry"]["revision"], st["registry"]["characters"])
                    write_state(self.user, nxt)
                    return response(200, supervisor.ok_bound(nxt, True), cache=True)

                raise AssertionError(f"unexpected route: {path}")

        return FakeClient

    def test_w1_end_to_end_scenario_and_launcher_event_validation_on_tmpfs(self):
        """Simulator wiring and oracle-mechanics test (distinct from native product qualification)."""
        with TemporaryDirectory() as temp:
            base = Path(temp)
            root = base / "data" / "w1"
            cfg = base / "config" / "w1.yaml"
            a_chars = root / supervisor.USER_A / "characters"
            a_chars.mkdir(parents=True)
            for n in (supervisor.W1_AVATAR_SHARED, supervisor.W1_AVATAR_CLONE, supervisor.W1_AVATAR_REBIND):
                (a_chars / n).write_bytes(supervisor.PNG)
            content_dir, scaffold_dir, sera, sprites, expected_seeded = self._make_bundled_fixture(base, sprite_count=28)
            fake_plugin = base / "index.mjs"
            fake_plugin.write_bytes(b"w1-entry")
            fake_client_cls = self._build_fake_st_http(root, sera, sprites)

            probe = {
                "mode": "w1",
                "namespaces": {n: f"{n}:[1]" for n in launcher.NAMESPACES},
                "stage": [1, 4], "usr": [1, 5], "supervisorSha256": "script", "nodeSha256": "node",
            }
            mounts = {p: {"fs": "tmpfs", "options": ["ro"], "propagation": []}
                      for p in ("/", "/usr", "/st", "/work", "/tmp", "/proc", "/dev", "/dev/pts", "/supervisor.py")}

            def fake_boundary(_probe):
                supervisor.emit(
                    "boundary", mode="w1", namespaces={n: f"{n}:[2]" for n in launcher.NAMESPACES},
                    stage=probe["stage"], usr=probe["usr"], lockSha256=launcher.LOCK_SHA,
                    entrySha256=launcher.W1_PLUGIN_SHA, supervisorSha256="script",
                    canaryInaccessible=True, sourceCreateErrno=30, loopback=True, mounts=mounts,
                )

            def fake_node(expected):
                supervisor.emit("node", version="v24.22.3", sha256=expected)

            def fake_server(_root, _cfg, enabled, failure_details=None):
                self.assertTrue(enabled)
                from contextlib import nullcontext
                return nullcontext()

            with (patch.object(supervisor, "check_boundary", side_effect=fake_boundary),
                  patch.object(supervisor, "verify_node", side_effect=fake_node),
                  patch.object(supervisor, "prepare_w1_root", return_value=(root, cfg)),
                  patch.object(supervisor, "ST_CONTENT_DIR", content_dir),
                  patch.object(supervisor, "ST_SCAFFOLD_DIR", scaffold_dir),
                  patch.object(supervisor, "PLUGIN", fake_plugin),
                  patch.object(supervisor, "digest", return_value=supervisor.W1_ENTRY_SHA),
                  patch.object(supervisor, "server", side_effect=fake_server),
                  patch.object(supervisor, "Client", fake_client_cls),
                  redirect_stdout(io.StringIO()) as out):
                code = supervisor.main(probe)

            self.assertEqual(code, 0, out.getvalue())
            raw_stream = out.getvalue().encode("ascii")
            self.assertLess(len(raw_stream), launcher.STREAM_LIMIT // 2)
            events, failure = launcher.interpret_events(raw_stream, probe, expected_seeded=expected_seeded)
            self.assertIsNone(failure)
            self.assertEqual([e["event"] for e in events],
                             ["boundary", "node", "w1_lifetime", "w1_stopped", "w1_lifetime", "complete"])
            self.assertEqual(events[2]["seededBCharacters"], expected_seeded)
            # Verify bundled character and all 28 sprites were preserved untouched in user B's characters dir.
            b_chars = root / supervisor.USER_B / "characters"
            self.assertEqual((b_chars / "default_Seraphina.png").read_bytes(), sera)
            for sname, sraw in sprites.items():
                self.assertEqual((b_chars / "Seraphina" / sname).read_bytes(), sraw)

    def test_w1_residue_failure_paths_fail_closed(self):
        cases = (
            ("ignored residue on resolve", {"ignore_residue": True}, "aResidueResolveOther", 200, True),
            ("ignored residue on mutate", {"ignore_residue_on_mutate": True}, "aResidueMutateOther", 200, True),
            ("auto-deleted residue on resolve", {"delete_residue": True}, "aResidueMutateOther", 200, False),
            ("auto-deleted residue on mutate", {"delete_residue_on_mutate": True}, None, None, False),
        )
        for mode, flag, expected_step, expected_status, residue_must_remain in cases:
            with self.subTest(mode=mode), TemporaryDirectory() as temp:
                base = Path(temp)
                root = base / "data" / "w1"
                a_chars = root / supervisor.USER_A / "characters"
                a_chars.mkdir(parents=True)
                for n in (supervisor.W1_AVATAR_SHARED, supervisor.W1_AVATAR_CLONE, supervisor.W1_AVATAR_REBIND):
                    (a_chars / n).write_bytes(supervisor.PNG)
                _cdir, _sdir, sera, sprites, expected_seeded = self._make_bundled_fixture(base, sprite_count=3)
                fake_client_cls = self._build_fake_st_http(root, sera, sprites, **flag)
                ctx = {}
                with (patch.object(supervisor, "Client", fake_client_cls),
                      self.assertRaises(supervisor.CheckFailed) as raised):
                    supervisor.run_w1_lifetime1(root, expected_seeded, ctx)
                err = raised.exception
                self.assertEqual(ctx, {})
                cards_dir = root / supervisor.USER_A / "chromaticHub" / "cards"
                residue_files = list(cards_dir.glob(f"*/{supervisor.W1_RESIDUE_NAME}"))
                if expected_step is not None:
                    self.assertEqual(err.details.get("step"), expected_step)
                    self.assertEqual(err.details.get("httpStatus"), expected_status)
                else:
                    self.assertIn("bad card dir", str(err))
                if residue_must_remain:
                    self.assertEqual(len(residue_files), 1)
                    self.assertEqual(residue_files[0].read_bytes(), supervisor.W1_RESIDUE_BYTES)
                else:
                    self.assertEqual(residue_files, [])

    def test_w1_unexpected_plugin_response_and_write_uncertain_diagnostics(self):
        # Recognized plugin error code and HTTP status retained; arbitrary message/body never exported.
        secret = "SENSITIVE_PRIVATE_BODY_TOKEN"
        resp_500 = response(500, {"ok": False, "code": "INTERNAL_ERROR", "message": secret, "recoverable": False}, cache=True)
        with self.assertRaises(supervisor.CheckFailed) as err_500:
            supervisor.expect_plugin_ok("aMutateAdd", resp_500)
        self.assertEqual(err_500.exception.details, {
            "step": "aMutateAdd", "httpStatus": 500, "pluginCode": "INTERNAL_ERROR",
        })
        self.assertNotIn(secret, str(err_500.exception))
        self.assertNotIn("uncertainMutation", err_500.exception.details)

        # Unrecognized codes are never exported.
        resp_weird = response(418, {"ok": False, "code": "UNRECOGNIZED_SECRET_CODE", "message": secret}, cache=True)
        with self.assertRaises(supervisor.CheckFailed) as err_weird:
            supervisor.expect_plugin_error("aResidueResolveOther", resp_weird, 503, "STORAGE_UNAVAILABLE", recoverable=False)
        self.assertEqual(err_weird.exception.details, {"step": "aResidueResolveOther", "httpStatus": 418})
        self.assertNotIn("UNRECOGNIZED_SECRET_CODE", str(err_weird.exception))
        self.assertNotIn(secret, str(err_weird.exception))

        # Received 503 WRITE_UNCERTAIN marks uncertainMutation=True, never retries, and captures storeInventory + cleanup.
        with TemporaryDirectory() as temp:
            root = Path(temp) / "w1"
            cid = "11111111-1111-4111-8111-111111111111"
            cdir = root / supervisor.USER_A / "chromaticHub" / "cards" / cid
            cdir.mkdir(parents=True)
            (cdir / "state.json").write_bytes(b"{}")
            (cdir / "state.json").chmod(0o600)

            client = Mock()
            client.request.return_value = response(
                503, {"ok": False, "code": "WRITE_UNCERTAIN", "message": secret, "recoverable": False}, cache=True,
            )
            proc, _wfd, close_write, _kill = self._fake_process(initial_output=b"ready\n", term_exit=0)
            details = {}
            try:
                with (patch.object(supervisor, "process_scope"),
                      patch.object(supervisor, "port_released"),
                      patch.object(supervisor, "check_descriptors"),
                      patch.object(supervisor, "wait_ready"),
                      patch.object(supervisor.subprocess, "Popen", return_value=proc)):
                    with self.assertRaises(supervisor.CheckFailed) as phase_err:
                        supervisor.run_w1_server_phase(
                            root, Path("/work/config/w1.yaml"), details,
                            lambda: supervisor.expect_plugin_ok(
                                "aMutateAdd",
                                supervisor.send_mutator(client, "aMutateAdd", supervisor.API + "mutate", {}, root),
                            ),
                        )
            finally:
                close_write()
            self.assertEqual(client.request.call_count, 1)
            d = phase_err.exception.details
            self.assertEqual(d["step"], "aMutateAdd")
            self.assertEqual(d["httpStatus"], 503)
            self.assertEqual(d["pluginCode"], "WRITE_UNCERTAIN")
            self.assertTrue(d["uncertainMutation"])
            self.assertIn(cid, d["storeInventory"][supervisor.USER_A]["cards"])
            self.assertTrue(d["lifecycle"]["gracefulShutdown"])
            self.assertTrue(d["lifecycle"]["cleanupOk"])
            self.assertNotIn(secret, json.dumps(d))

    def test_uncertain_mutator_timeout_never_retries_and_records_inventory_and_cleanup(self):
        with TemporaryDirectory() as temp:
            root = Path(temp) / "w1"
            cid = "11111111-1111-4111-8111-111111111111"
            cdir = root / supervisor.USER_A / "chromaticHub" / "cards" / cid
            cdir.mkdir(parents=True)
            (cdir / "state.json").write_bytes(b"{}")
            (cdir / "state.json").chmod(0o600)

            client = Mock()
            client.request.side_effect = supervisor.CheckFailed("HTTP request timed out")
            with self.assertRaises(supervisor.CheckFailed) as raised:
                supervisor.send_mutator(client, "aMutateAdd", supervisor.API + "mutate", {}, root)
            # Single-shot: never retries on timeout.
            self.assertEqual(client.request.call_count, 1)
            self.assertTrue(raised.exception.details["uncertainMutation"])
            self.assertEqual(raised.exception.details["step"], "aMutateAdd")
            self.assertIn(cid, raised.exception.details["storeInventory"][supervisor.USER_A]["cards"])

            # Verify run_w1_server_phase + server() preserves uncertainMutation/storeInventory AND observes cleanup.
            proc, _wfd, close_write, _kill = self._fake_process(initial_output=b"ready\n", term_exit=0)
            details = {}
            try:
                with (patch.object(supervisor, "process_scope") as scope,
                      patch.object(supervisor, "port_released") as port,
                      patch.object(supervisor, "check_descriptors"),
                      patch.object(supervisor, "wait_ready"),
                      patch.object(supervisor.subprocess, "Popen", return_value=proc)):
                    with self.assertRaises(supervisor.CheckFailed) as phase_err:
                        supervisor.run_w1_server_phase(
                            root, Path("/work/config/w1.yaml"), details,
                            lambda: supervisor.send_mutator(client, "aPostRestartMutate", supervisor.API + "mutate", {}, root),
                        )
            finally:
                close_write()
            self.assertEqual(scope.call_count, 2)
            self.assertEqual(port.call_count, 2)
            self.assertTrue(phase_err.exception.details["uncertainMutation"])
            self.assertEqual(phase_err.exception.details["step"], "aPostRestartMutate")
            self.assertIn("storeInventory", phase_err.exception.details)
            self.assertTrue(phase_err.exception.details["lifecycle"]["gracefulShutdown"])
            self.assertTrue(phase_err.exception.details["lifecycle"]["cleanupOk"])
