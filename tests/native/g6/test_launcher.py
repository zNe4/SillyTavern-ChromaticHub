"""Synthetic verification only. No Bubblewrap or SillyTavern processes."""

from contextlib import ExitStack, redirect_stdout
import errno
import hashlib
import io
import json
import os
from pathlib import Path
import stat
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import launcher


class LauncherTests(unittest.TestCase):
    def test_default_prints_help_and_never_spawns(self):
        with patch.object(launcher.subprocess, "Popen") as spawn, redirect_stdout(io.StringIO()) as out:
            self.assertEqual(launcher.main([]), 0)
        spawn.assert_not_called()
        self.assertIn("--run-read-only", out.getvalue())

    def test_exact_fixed_profile_and_missing_flag(self):
        argv = launcher.build_argv(11, 12, 13, {"sample": 1})
        expected = """
          /usr/bin/bwrap --unshare-user --unshare-pid --unshare-ipc --unshare-uts --unshare-net
          --uid 1000 --gid 1000 --disable-userns --assert-userns-disabled --cap-drop ALL
          --new-session --die-with-parent --hostname chromatic-g6 --clearenv --sync-fd 13
          --ro-bind /usr /usr --ro-bind-fd 11 /st --ro-bind-data 12 /supervisor.py
          --perms 1777 --size 2147483648 --tmpfs /work --perms 1777 --size 536870912 --tmpfs /tmp
          --proc /proc --dev /dev
          --symlink usr/bin /bin --symlink usr/lib /lib --symlink usr/lib /lib64
          --setenv PATH /usr/bin --setenv HOME /work/home --setenv TMPDIR /tmp
          --setenv LANG C.UTF-8 --setenv LC_ALL C.UTF-8 --setenv XDG_CONFIG_HOME /work/home/.config
          --setenv XDG_CACHE_HOME /work/home/.cache --setenv XDG_DATA_HOME /work/home/.local/share
          --setenv XDG_STATE_HOME /work/home/.local/state --setenv XDG_RUNTIME_DIR /work/runtime
          --remount-ro / --chdir /work -- /usr/bin/python3 -I -B /supervisor.py {"sample":1}
        """
        self.assertEqual(argv, expected.split())
        required_flags = {arg for arg in argv[1:argv.index("--")] if arg.startswith("--")}
        help_text = "\n".join(f"   {flag} description" for flag in required_flags)
        launcher.verify_features(help_text, argv)
        for flag in ("--ro-bind-fd", "--disable-userns", "--remount-ro", "--sync-fd"):
            with self.subTest(flag=flag), self.assertRaisesRegex(launcher.Refusal, flag):
                launcher.verify_features(help_text.replace(" " + flag + " ", " "), argv)

    def test_stage_location_and_nested_mount(self):
        with patch.dict(os.environ, {"HOME": "/home/synthetic"}):
            prefix = "/home/synthetic/.local/state/chromatic-hub/g6-inputs"
            self.assertEqual(launcher.stage_parent(prefix + "/ok_1/st"), prefix + "/ok_1")
            for path in (prefix + "/../st", prefix + "/run/sub/st", "/tmp/st"):
                with self.subTest(path=path), self.assertRaises(launcher.Refusal):
                    launcher.stage_parent(path)
        launcher.no_nested_mounts("/root/st", ["/root/st", "/root/st-sibling/mnt"])
        with self.assertRaises(launcher.Refusal):
            launcher.no_nested_mounts("/root/st", ["/root/st/submount"])
        with patch.object(launcher.Path, "read_text", return_value=r"1 0 8:1 / /a\040b rw - ext4 /dev/x rw"):
            self.assertEqual(launcher.host_mountpoints(), ["/a b"])

    def test_open_directory_refuses_symlink_and_pins_object(self):
        with TemporaryDirectory() as temp:
            base = Path(temp)
            stage = base / "st"
            stage.mkdir()
            (stage / "original").write_text("original")
            (base / "alias").symlink_to(stage, target_is_directory=True)
            with self.assertRaises(OSError), launcher.open_directory(str(base / "alias")):
                self.fail("symlink accepted")
            with launcher.open_directory(str(stage)) as fd:
                opened = launcher.identity(fd)
                stage.rename(base / "old")
                stage.mkdir()
                (stage / "replacement").write_text("replacement")
                self.assertEqual(launcher.identity(fd), opened)
                self.assertEqual(set(launcher.scan_stage(fd)), {"original"})
                with self.assertRaises(launcher.Refusal):
                    launcher.require_open_path(fd, str(stage))

    def test_manifest_covers_files_modes_directories_and_relative_links(self):
        with TemporaryDirectory() as temp, launcher.open_directory(temp) as fd:
            root = Path(temp)
            (root / "package").mkdir()
            (root / "package/run").write_bytes(b"bytes")
            (root / "bin").mkdir()
            (root / "bin/run").symlink_to("../package/run")
            expected = {
                "bin": ["dir", (root / "bin").stat().st_mode & 0o7777],
                "bin/run": ["link", "../package/run"],
                "package": ["dir", (root / "package").stat().st_mode & 0o7777],
                "package/run": ["file", (root / "package/run").stat().st_mode & 0o7777,
                                hashlib.sha256(b"bytes").hexdigest()],
            }
            self.assertEqual(launcher.scan_stage(fd), expected)
            with patch.object(launcher, "verify_stage_shape"), patch.object(launcher, "host_mountpoints", return_value=[]):
                first = launcher.stage_manifest(fd, temp)
                self.assertEqual(first, launcher.stage_manifest(fd, temp))
                (root / "package/run").chmod(0o755)
                self.assertNotEqual(first, launcher.stage_manifest(fd, temp))
                with patch.object(launcher, "host_mountpoints", return_value=[temp + "/bin"]):
                    with self.assertRaisesRegex(launcher.Refusal, "nested mount"):
                        launcher.stage_manifest(fd, temp)

    def test_unsafe_links_and_special_nodes_are_refused(self):
        with TemporaryDirectory() as temp, launcher.open_directory(temp) as fd:
            root = Path(temp)
            (root / "file").touch()
            (root / "dir").mkdir()
            (root / "directory-link").symlink_to("dir")
            link = root / "link"
            for target in ("/file", "missing", "../file", "file/", "link", "directory-link/../../file"):
                with self.subTest(target=target):
                    link.symlink_to(target)
                    with self.assertRaises(launcher.Refusal):
                        launcher.scan_stage(fd)
                    link.unlink()
            os.mkfifo(link)
            with self.assertRaisesRegex(launcher.Refusal, "special node"):
                launcher.scan_stage(fd)

    def test_source_shape_requires_pins_and_only_shipping_plugin(self):
        base = ["file", 0o644, ""]
        ship = ["file", 0o644, launcher.PLUGIN_SHA]
        entries = {
            "server.js": ["file", 0o644, launcher.SERVER_SHA],
            "package-lock.json": ["file", 0o644, launcher.LOCK_SHA],
            ".npmrc": ["file", 0o644, launcher.NPMRC_SHA],
            "plugins/chromatic-hub/index.mjs": ship,
            "plugins/chromatic-hub": ["dir", 0o755],
            "plugins/chromatic-hub/src": ["dir", 0o755],
            "data": ["dir", 0o755],
            "data/.gitkeep": base,
            "node_modules": ["dir", 0o755],
        }
        product_sha = launcher.sha(launcher.encode([["index.mjs", launcher.PLUGIN_SHA]]))
        with patch.object(launcher, "PLUGIN_FILES_SHA", product_sha):
            launcher.verify_stage_shape(entries)
            for name, item in (("plugins/other/index.js", base), (".npmrc", base),
                               ("package-lock.json", base), ("data/user", base), ("config.yaml", base)):
                with self.subTest(name=name), self.assertRaises(launcher.Refusal):
                    launcher.verify_stage_shape({**entries, name: item})

    def test_spawn_uses_same_opened_source_and_only_setup_fds(self):
        before = b"manifest"
        script = b"supervisor"
        dummy_canary = b"synthetic digest input"
        args = SimpleNamespace(stage="/synthetic/st", manifest_sha256=launcher.sha(before),
                               supervisor_sha256=launcher.sha(script),
                               canary_sha256=launcher.sha(dummy_canary), node_sha256="node")
        with TemporaryDirectory() as temp, launcher.open_directory(temp) as fd:
            with ExitStack() as stack:
                stack.enter_context(patch.object(launcher, "read_regular",
                    side_effect=(before, dummy_canary, script, dummy_canary)))
                for name, value in (("require_open_path", None), ("host_mountpoints", []),
                                    ("check_usr", [1, 2]), ("verify_runtime", {}),
                                    ("stage_manifest", before), ("interpret_events", ([], None))):
                    stack.enter_context(patch.object(launcher, name, return_value=value))
                stack.enter_context(patch.object(launcher, "collect", return_value=(
                    {"stdout": b"", "stderr": b""}, None, True)))
                fake = SimpleNamespace(stdout=io.BytesIO(), stderr=io.BytesIO(), returncode=3)
                out = stack.enter_context(redirect_stdout(io.StringIO()))

                def spawn(argv, **kwargs):
                    stage_fd, script_fd, sync_fd = kwargs["pass_fds"]
                    self.assertEqual((stage_fd, launcher.identity(stage_fd)), (fd, launcher.identity(fd)))
                    self.assertEqual(os.read(script_fd, 128), script)
                    self.assertTrue(stat.S_ISFIFO(os.fstat(sync_fd).st_mode))
                    self.assertEqual(argv[argv.index("--ro-bind-fd") + 1], str(fd))
                    self.assertEqual(kwargs["env"], {})
                    self.assertTrue(kwargs["close_fds"] and kwargs["start_new_session"])
                    self.assertEqual(kwargs["stdin"], launcher.subprocess.DEVNULL)
                    self.assertEqual(kwargs["stdout"], launcher.subprocess.PIPE)
                    self.assertEqual(kwargs["stderr"], launcher.subprocess.PIPE)
                    return fake

                with patch.object(launcher.subprocess, "Popen", side_effect=spawn) as fake_spawn:
                    self.assertEqual(launcher.run_read_only(args, "/synthetic", fd, before, fd), 1)
                fake_spawn.assert_called_once()
                self.assertEqual(json.loads(out.getvalue())["sandboxExit"], 3)

    def test_capture_bounds_streams_and_terminates_on_timeout(self):
        for output, expected in ((b"x" * 64, "sandbox output truncated"), (b"", "sandbox timed out")):
            with self.subTest(expected=expected), ExitStack() as stack:
                read, write = os.pipe()
                life_read, life_write = os.pipe()
                stack.callback(os.close, life_read)
                fake = Mock(returncode=None)
                fake.stdout = stack.enter_context(os.fdopen(read, "rb"))
                stderr_read, stderr_write = os.pipe()
                os.close(stderr_write)
                fake.stderr = stack.enter_context(os.fdopen(stderr_read, "rb"))

                def stop():
                    os.close(write)
                    os.close(life_write)
                    fake.returncode = -15

                fake.terminate.side_effect = stop
                os.write(write, output)
                with patch.object(launcher, "STREAM_LIMIT", 32):
                    streams, failure, closed = launcher.collect(fake, life_read, 0.05)
                self.assertEqual(failure, expected)
                self.assertTrue(closed)
                self.assertLessEqual(len(streams["stdout"]), 32)
                fake.terminate.assert_called_once()

    def test_missing_or_inconsistent_evidence_fails(self):
        probe = {
            "namespaces": {name: f"{name}:[1]" for name in launcher.NAMESPACES},
            "stage": [1, 4], "usr": [1, 5], "supervisorSha256": "script", "nodeSha256": "node",
        }
        mounts = dict.fromkeys(("/", "/usr", "/st", "/work", "/tmp", "/proc", "/dev",
                                "/dev/pts", "/supervisor.py"), {"fs": "test", "options": []})
        events = [
            {"event": "boundary", "namespaces": {name: f"{name}:[2]" for name in launcher.NAMESPACES},
             "stage": probe["stage"], "usr": probe["usr"], "supervisorSha256": "script",
             "lockSha256": launcher.LOCK_SHA, "entrySha256": launcher.PLUGIN_SHA,
             "canaryInaccessible": True, "loopback": True, "sourceCreateErrno": errno.EROFS, "mounts": mounts},
            {"event": "node", "version": "v24.22.3", "sha256": "node"},
            *[{"event": "case", "name": case, "http": http, "shutdown": "SIGTERM, exit 0, port released",
               "integrity": {"pngSha256": launcher.PNG_SHA, "sidecarAbsent": True, "entrySha256": launcher.PLUGIN_SHA}}
              for case, http in zip(launcher.CASES, launcher.HTTP_STATUS, strict=True)],
            {"event": "complete", "entrySha256": launcher.PLUGIN_SHA},
        ]

        def encoded(items):
            return b"\n".join(map(launcher.encode, items)) + b"\n"

        self.assertIsNone(launcher.interpret_events(encoded(events), probe)[1])
        self.assertIsNotNone(launcher.interpret_events(encoded(events[:-1]), probe)[1])
        events[0]["mounts"] = {}
        self.assertIsNotNone(launcher.interpret_events(encoded(events), probe)[1])
        events[0]["mounts"] = mounts
        events[3]["http"] = {"resolve": 200}
        self.assertIsNotNone(launcher.interpret_events(encoded(events), probe)[1])

    def test_structured_failure_evidence_is_compatible_with_launcher_stream_limit(self):
        import supervisor

        script_path = Path(launcher.__file__).with_name("supervisor.py")
        self.assertLessEqual(script_path.stat().st_size, launcher.STREAM_LIMIT)

        # Build worst-case bounded startup diagnostics (adversarial escape-heavy output) plus lifecycle.
        read_fd, write_fd = os.pipe()
        pipe = os.fdopen(read_fd, "rb")
        log = supervisor.ServerLog(pipe)
        try:
            os.write(write_fd, b"Node version: v24.22.3\nError: EROFS: read-only file system, open '/st/x'\n")
            os.write(write_fd, ('"' + "\u2603\\").encode("utf-8") * 2000)
        finally:
            os.close(write_fd)
            log.reader.join(timeout=5)
            pipe.close()

        probe = {
            "namespaces": {name: f"{name}:[1]" for name in launcher.NAMESPACES},
            "stage": [1, 4], "usr": [1, 5], "supervisorSha256": "script", "nodeSha256": "node",
        }
        mounts = {path: {"fs": "tmpfs", "options": ["nodev", "nosuid", "relatime", "ro"], "propagation": []}
                  for path in ("/", "/usr", "/st", "/work", "/tmp", "/proc", "/dev", "/dev/pts", "/supervisor.py")}
        failure_events = [
            {"event": "boundary", "namespaces": {name: f"{name}:[2]" for name in launcher.NAMESPACES},
             "stage": probe["stage"], "usr": probe["usr"], "supervisorSha256": "script",
             "lockSha256": launcher.LOCK_SHA, "entrySha256": launcher.PLUGIN_SHA,
             "canaryInaccessible": True, "loopback": True, "sourceCreateErrno": errno.EROFS, "mounts": mounts},
            {"event": "node", "version": "v24.22.3", "sha256": "node"},
            *[{"event": "case", "name": case, "http": http, "shutdown": "SIGTERM, exit 0, port released",
               "integrity": {"pngSha256": launcher.PNG_SHA, "sidecarAbsent": True, "entrySha256": launcher.PLUGIN_SHA}}
              for case, http in zip(launcher.CASES[:2], launcher.HTTP_STATUS[:2], strict=True)],
            {
                "event": "failure",
                "phase": "multi-user",
                "reason": "SillyTavern reported a startup, plugin or filesystem error",
                "diagnostics": log.diagnostics(),
                "lifecycle": {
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
                },
            },
        ]
        stream = b"".join(
            (json.dumps(item, sort_keys=True) + "\n").encode("ascii") for item in failure_events
        )
        self.assertLess(len(stream), launcher.STREAM_LIMIT)

        with ExitStack() as stack:
            out_r, out_w = os.pipe()
            err_r, err_w = os.pipe()
            life_r, life_w = os.pipe()
            stack.callback(os.close, life_r)
            fake = Mock(returncode=1)
            fake.stdout = stack.enter_context(os.fdopen(out_r, "rb"))
            fake.stderr = stack.enter_context(os.fdopen(err_r, "rb"))
            os.write(out_w, stream)
            os.close(out_w)
            os.close(err_w)
            os.close(life_w)
            buffers, collect_failure, closed = launcher.collect(fake, life_r, 5)

        self.assertIsNone(collect_failure)
        self.assertTrue(closed)
        parsed, evidence_failure = launcher.interpret_events(buffers["stdout"], probe)
        self.assertEqual(evidence_failure, "missing or inconsistent supervisor evidence")
        self.assertEqual(len(parsed), len(failure_events))
        self.assertEqual(parsed[-1]["event"], "failure")
        self.assertEqual(parsed[-1]["diagnostics"]["matchedMarker"], "erofs")
        self.assertTrue(parsed[-1]["diagnostics"]["excerptOmitted"])
        self.assertFalse(parsed[-1]["diagnostics"]["logLimitExceeded"])
        self.assertTrue(parsed[-1]["lifecycle"]["cleanupOk"])
