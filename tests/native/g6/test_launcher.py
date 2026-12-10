"""Synthetic verification only. No Bubblewrap or SillyTavern processes."""

from contextlib import ExitStack, redirect_stdout
import copy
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
        self.assertEqual(launcher.SUPERVISOR_SOURCE_LIMIT, 128 * 1024)
        self.assertEqual(launcher.STREAM_LIMIT, 64 * 1024)
        self.assertLessEqual(script_path.stat().st_size, launcher.SUPERVISOR_SOURCE_LIMIT)

        # Verify source admission accepts up to SUPERVISOR_SOURCE_LIMIT and rejects larger files.
        with TemporaryDirectory() as tmp_src, launcher.open_directory(tmp_src) as sfd:
            (Path(tmp_src) / "ok.py").write_bytes(b"x" * launcher.SUPERVISOR_SOURCE_LIMIT)
            (Path(tmp_src) / "too_big.py").write_bytes(b"x" * (launcher.SUPERVISOR_SOURCE_LIMIT + 1))
            self.assertEqual(len(launcher.read_regular(sfd, "ok.py", launcher.SUPERVISOR_SOURCE_LIMIT)),
                             launcher.SUPERVISOR_SOURCE_LIMIT)
            with self.assertRaisesRegex(launcher.Refusal, "exceeds its size limit"):
                launcher.read_regular(sfd, "too_big.py", launcher.SUPERVISOR_SOURCE_LIMIT)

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

    def test_w1_mode_pins_match_single_line_derivative_and_reject_cross_mode(self):
        repo_root = Path(__file__).resolve().parents[3]
        shipping = (repo_root / "index.mjs").read_bytes()
        needle = b"const writeEnabled = false;"
        self.assertEqual(shipping.count(needle), 1)
        derived = shipping.replace(needle, b"const writeEnabled = true;", 1)
        src_files = sorted((repo_root / "src").glob("*.mjs"))
        ship_prod = [["index.mjs", launcher.sha(shipping)]] + [
            [f"src/{p.name}", launcher.sha(p.read_bytes())] for p in src_files
        ]
        der_prod = [["index.mjs", launcher.sha(derived)]] + [
            [f"src/{p.name}", launcher.sha(p.read_bytes())] for p in src_files
        ]
        self.assertEqual(launcher.sha(shipping), launcher.PLUGIN_SHA)
        self.assertEqual(launcher.sha(launcher.encode(ship_prod)), launcher.PLUGIN_FILES_SHA)
        self.assertEqual(launcher.sha(derived), launcher.W1_PLUGIN_SHA)
        self.assertEqual(launcher.sha(launcher.encode(der_prod)), launcher.W1_PLUGIN_FILES_SHA)

        common = {
            "server.js": ["file", 0o644, launcher.SERVER_SHA],
            "package-lock.json": ["file", 0o644, launcher.LOCK_SHA],
            ".npmrc": ["file", 0o644, launcher.NPMRC_SHA],
            "plugins/chromatic-hub": ["dir", 0o755],
            "plugins/chromatic-hub/src": ["dir", 0o755],
            "data": ["dir", 0o755],
            "data/.gitkeep": ["file", 0o644, ""],
            "node_modules": ["dir", 0o755],
            **{f"plugins/chromatic-hub/src/{p.name}": ["file", 0o644, launcher.sha(p.read_bytes())]
               for p in src_files},
        }
        ro_entries = {**common, "plugins/chromatic-hub/index.mjs": ["file", 0o644, launcher.PLUGIN_SHA]}
        w1_entries = {**common, "plugins/chromatic-hub/index.mjs": ["file", 0o644, launcher.W1_PLUGIN_SHA]}

        launcher.verify_stage_shape(ro_entries, "read-only")
        launcher.verify_stage_shape(w1_entries, "w1")
        with self.assertRaisesRegex(launcher.Refusal, "index.mjs differs"):
            launcher.verify_stage_shape(w1_entries, "read-only")
        with self.assertRaisesRegex(launcher.Refusal, "index.mjs differs"):
            launcher.verify_stage_shape(ro_entries, "w1")
        with self.assertRaisesRegex(launcher.Refusal, "unknown qualification mode"):
            launcher.verify_stage_shape(ro_entries, "invalid")

    def test_w1_cli_modes_mutually_exclusive_and_probe_carries_mode(self):
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(launcher.main([]), 0)
        self.assertIn("--run-w1", out.getvalue())
        self.assertIn("--manifest-w1", out.getvalue())

        with self.assertRaises(SystemExit), patch.object(launcher.sys, "stderr", io.StringIO()):
            launcher.main(["--run-read-only", "--run-w1", "--stage", "/x/st"])
        with self.assertRaises(SystemExit), patch.object(launcher.sys, "stderr", io.StringIO()):
            launcher.main(["--manifest", "--manifest-w1", "--stage", "/x/st"])

        with TemporaryDirectory() as temp:
            base = Path(temp)
            (base / "default" / "content" / "Seraphina").mkdir(parents=True)
            (base / "default" / "scaffold").mkdir(parents=True)
            (base / "default" / "scaffold" / "README.md").write_text("scaffold", encoding="utf-8")
            sera = b"synthetic-seraphina"
            joy = b"synthetic-joy"
            (base / "default" / "content" / "default_Seraphina.png").write_bytes(sera)
            (base / "default" / "content" / "Seraphina" / "joy.png").write_bytes(joy)
            (base / "default" / "content" / "index.json").write_text(json.dumps([
                {"type": "character", "filename": "default_Seraphina.png"},
                {"type": "sprites", "filename": "Seraphina"},
            ]), encoding="utf-8")
            with launcher.open_directory(temp) as fd:
                entries = launcher.scan_stage(fd)
                before = launcher.encode({"rootMode": 0o755, "entries": entries})
                script = b"supervisor"
                canary = b"synthetic canary"
                (base / "manifest.json").write_bytes(before)
                (base / "boundary-canary.txt").write_bytes(canary)
                args = SimpleNamespace(stage="/synthetic/st", manifest_sha256=launcher.sha(before),
                                       supervisor_sha256=launcher.sha(script),
                                       canary_sha256=launcher.sha(canary), node_sha256="node")
                real_read_regular = launcher.read_regular
                seen_limits = []

                def tracked_read_regular(dir_fd, name, limit):
                    seen_limits.append((name, limit))
                    if name == "supervisor.py":
                        return script
                    return real_read_regular(dir_fd, name, limit)

                with ExitStack() as stack:
                    stack.enter_context(patch.object(launcher, "read_regular", side_effect=tracked_read_regular))
                    for name, value in (("require_open_path", None), ("host_mountpoints", []),
                                        ("check_usr", [1, 2]), ("verify_runtime", {})):
                        stack.enter_context(patch.object(launcher, name, return_value=value))
                    interp = stack.enter_context(patch.object(launcher, "interpret_events", return_value=([], None)))
                    sm = stack.enter_context(patch.object(launcher, "stage_manifest", return_value=before))
                    stack.enter_context(patch.object(launcher, "collect", return_value=(
                        {"stdout": b"", "stderr": b""}, None, True)))
                    fake = SimpleNamespace(stdout=io.BytesIO(), stderr=io.BytesIO(), returncode=0)
                    out = stack.enter_context(redirect_stdout(io.StringIO()))

                    def spawn(argv, **_kwargs):
                        probe = json.loads(argv[-1])
                        self.assertEqual(probe["mode"], "w1")
                        self.assertNotIn("expectedSeeded", probe)
                        return fake

                    with patch.object(launcher.subprocess, "Popen", side_effect=spawn):
                        self.assertEqual(launcher.run_sandbox(args, "/synthetic", fd, before, fd, mode="w1"), 0)
                    sm.assert_called_once_with(fd, "/synthetic/st", "w1")
                    self.assertIn(("supervisor.py", launcher.SUPERVISOR_SOURCE_LIMIT), seen_limits)
                    expected_seeded = {
                        "default_Seraphina.png": launcher.sha(sera),
                        "Seraphina": {"joy.png": launcher.sha(joy)},
                    }
                    self.assertEqual(interp.call_args.kwargs["expected_seeded"], expected_seeded)
                    parsed = json.loads(out.getvalue())
                    self.assertEqual(parsed["mode"], "w1")
                    self.assertEqual(parsed["status"], "PASS")

    def test_expected_w1_seeded_derives_character_and_sprites_and_rejects_defects(self):
        with TemporaryDirectory() as temp:
            base = Path(temp)
            con = base / "default" / "content"
            (con / "Seraphina").mkdir(parents=True)
            (base / "default" / "scaffold").mkdir(parents=True)
            (base / "default" / "scaffold" / "README.md").write_text("ok", encoding="utf-8")
            sera = b"synthetic-seraphina"
            (con / "default_Seraphina.png").write_bytes(sera)
            sprites = {}
            for i in range(1, 29):
                name = f"sprite_{i:02d}.png"
                raw = f"sprite-{i}".encode("ascii")
                (con / "Seraphina" / name).write_bytes(raw)
                sprites[name] = launcher.sha(raw)
            index_items = [
                {"type": "settings", "filename": "settings.json"},
                {"type": "character", "filename": "default_Seraphina.png"},
                {"type": "sprites", "filename": "Seraphina"},
            ]
            (con / "index.json").write_text(json.dumps(index_items), encoding="utf-8")
            with launcher.open_directory(temp) as sfd:
                entries = launcher.scan_stage(sfd)
                self.assertEqual(launcher.expected_w1_seeded(sfd, entries), {
                    "default_Seraphina.png": launcher.sha(sera),
                    "Seraphina": sprites,
                })

                # Unexpected scaffold index rejected.
                with self.assertRaisesRegex(launcher.Refusal, "scaffold"):
                    launcher.expected_w1_seeded(sfd, {**entries, "default/scaffold/index.json": ["file", 0o644, "0" * 64]})
                # Manifest digest mismatch for index.json rejected.
                with self.assertRaisesRegex(launcher.Refusal, "index changed"):
                    launcher.expected_w1_seeded(sfd, {**entries, "default/content/index.json": ["file", 0o644, "0" * 64]})
                # Missing sprite dir rejected.
                no_sprites = {k: v for k, v in entries.items() if not k.startswith("default/content/Seraphina/")}
                with self.assertRaisesRegex(launcher.Refusal, "empty bundled sprites"):
                    launcher.expected_w1_seeded(sfd, no_sprites)
                # Nested subdirectory inside sprites rejected.
                nested = {**entries, "default/content/Seraphina/nested": ["dir", 0o755],
                          "default/content/Seraphina/nested/x.png": ["file", 0o644, "1" * 64]}
                with self.assertRaisesRegex(launcher.Refusal, "non-regular sprite|nested"):
                    launcher.expected_w1_seeded(sfd, nested)
                # Symlink inside sprites rejected.
                linked = {**entries, "default/content/Seraphina/link.png": ["link", "sprite_01.png"]}
                with self.assertRaisesRegex(launcher.Refusal, "non-regular sprite"):
                    launcher.expected_w1_seeded(sfd, linked)

            # Character-only index (missing sprites) rejected.
            (con / "index.json").write_text(json.dumps([
                {"type": "character", "filename": "default_Seraphina.png"},
            ]), encoding="utf-8")
            with launcher.open_directory(temp) as sfd:
                with self.assertRaisesRegex(launcher.Refusal, "incomplete bundled"):
                    launcher.expected_w1_seeded(sfd, launcher.scan_stage(sfd))

            # Traversal path rejected.
            (con / "index.json").write_text(json.dumps([
                {"type": "character", "filename": "../escape.png"},
            ]), encoding="utf-8")
            with launcher.open_directory(temp) as sfd:
                with self.assertRaisesRegex(launcher.Refusal, "unsafe bundled"):
                    launcher.expected_w1_seeded(sfd, launcher.scan_stage(sfd))

    def _valid_w1_fixture(self):
        probe = {
            "mode": "w1",
            "namespaces": {name: f"{name}:[1]" for name in launcher.NAMESPACES},
            "stage": [1, 4], "usr": [1, 5], "supervisorSha256": "script", "nodeSha256": "node",
        }
        mounts = {path: {"fs": "tmpfs", "options": ["ro"], "propagation": []}
                  for path in ("/", "/usr", "/st", "/work", "/tmp", "/proc", "/dev", "/dev/pts", "/supervisor.py")}
        ids1 = {
            "aCardId": "11111111-1111-4111-8111-111111111111",
            "aCharId": "22222222-2222-4222-8222-222222222222",
            "aCloneId": "33333333-3333-4333-8333-333333333333",
            "bCardId": "44444444-4444-4444-8444-444444444444",
            "bCharId": "55555555-5555-4555-8555-555555555555",
        }
        ids2 = {**ids1, "aChar2Id": "66666666-6666-4666-8666-666666666666"}
        seeded_b = {
            "default_Seraphina.png": "a" * 64,
            "Seraphina": {f"sprite_{i:02d}.png": f"{i:064x}" for i in range(1, 29)},
        }
        oracle1 = {
            "aStateSha256": "1" * 64,
            "aCloneStateSha256": "2" * 64,
            "bStateSha256": "3" * 64,
            "aCharacters": {launcher.W1_AVATAR_CLONE: launcher.PNG_SHA, launcher.W1_AVATAR_REBIND: launcher.PNG_SHA},
            "bCharacters": {**copy.deepcopy(seeded_b), launcher.W1_AVATAR_SHARED: launcher.PNG_SHA,
                            launcher.W1_AVATAR_REBIND: launcher.PNG_SHA},
            "residueCleared": True,
        }
        oracle2 = {**copy.deepcopy(oracle1), "aStateSha256": "4" * 64}
        events = [
            {"event": "boundary", "mode": "w1",
             "namespaces": {name: f"{name}:[2]" for name in launcher.NAMESPACES},
             "stage": probe["stage"], "usr": probe["usr"], "supervisorSha256": "script",
             "lockSha256": launcher.LOCK_SHA, "entrySha256": launcher.W1_PLUGIN_SHA,
             "canaryInaccessible": True, "loopback": True, "sourceCreateErrno": errno.EROFS, "mounts": mounts},
            {"event": "node", "version": "v24.22.3", "sha256": "node"},
            {"event": "w1_lifetime", "lifetime": 1, "entrySha256": launcher.W1_PLUGIN_SHA,
             "ids": ids1, "steps": copy.deepcopy(launcher.W1_LIFE1_STEPS), "seededBCharacters": seeded_b,
             "oracle": oracle1, "shutdown": "SIGTERM, exit 0, port released"},
            {"event": "w1_stopped", "entrySha256": launcher.W1_PLUGIN_SHA, "ids": ids1,
             "oracle": copy.deepcopy(oracle1)},
            {"event": "w1_lifetime", "lifetime": 2, "entrySha256": launcher.W1_PLUGIN_SHA,
             "ids": ids2, "steps": copy.deepcopy(launcher.W1_LIFE2_STEPS),
             "oracle": oracle2, "shutdown": "SIGTERM, exit 0, port released"},
            {"event": "complete", "mode": "w1", "entrySha256": launcher.W1_PLUGIN_SHA},
        ]
        return probe, events

    def test_w1_event_interpretation_enforces_mode_pins_uuids_and_oracle_continuity(self):
        def enc(items):
            return b"\n".join(map(launcher.encode, items)) + b"\n"

        probe, events = self._valid_w1_fixture()
        expected_seeded = copy.deepcopy(events[2]["seededBCharacters"])
        stream = enc(events)
        self.assertLess(len(stream), launcher.STREAM_LIMIT // 2)
        self.assertIsNone(launcher.interpret_events(stream, probe, expected_seeded=expected_seeded)[1])

        # Cross-mode rejection: W1 events fail under read-only probe.
        ro_probe = {k: v for k, v in probe.items() if k != "mode"}
        self.assertIsNotNone(launcher.interpret_events(stream, ro_probe)[1])

        # Mutations that must be rejected under W1 mode.
        def mutated(mutate_fn):
            p, ev = self._valid_w1_fixture()
            mutate_fn(ev)
            return p, enc(ev)

        def set_seeded(ev, new_seeded):
            ev[2]["seededBCharacters"] = copy.deepcopy(new_seeded)
            b_chars = {**copy.deepcopy(new_seeded), launcher.W1_AVATAR_SHARED: launcher.PNG_SHA,
                       launcher.W1_AVATAR_REBIND: launcher.PNG_SHA}
            ev[2]["oracle"]["bCharacters"] = copy.deepcopy(b_chars)
            ev[3]["oracle"]["bCharacters"] = copy.deepcopy(b_chars)
            ev[4]["oracle"]["bCharacters"] = copy.deepcopy(b_chars)

        bad_cases = (
            ("shipping pin in boundary", lambda e: e[0].update({"entrySha256": launcher.PLUGIN_SHA})),
            ("missing mode in boundary", lambda e: e[0].pop("mode")),
            ("missing stopped event", lambda e: e.pop(3)),
            ("duplicate card UUID", lambda e: e[2]["ids"].update({"bCardId": e[2]["ids"]["aCardId"]})),
            ("non-v4 UUID", lambda e: e[2]["ids"].update({"aCardId": "11111111-1111-1111-8111-111111111111"})),
            ("UUID drift across restart", lambda e: e[4]["ids"].update({"aCardId": "99999999-9999-4999-8999-999999999999"})),
            ("missing G6W-R1 step", lambda e: e[2]["steps"].pop("bOrphanExclusion")),
            ("wrong residue code", lambda e: e[2]["steps"]["aResidueResolveOther"].update({"status": 200})),
            ("stopped oracle drift", lambda e: e[3]["oracle"].update({"bStateSha256": "f" * 64})),
            ("post-restart digest unchanged", lambda e: e[4]["oracle"].update({"aStateSha256": e[2]["oracle"]["aStateSha256"]})),
            ("clone digest changed on restart", lambda e: e[4]["oracle"].update({"aCloneStateSha256": "e" * 64})),
            ("residue not cleared", lambda e: e[2]["oracle"].update({"residueCleared": False})),
            ("empty seededBCharacters", lambda e: set_seeded(e, {})),
            ("character-only seededBCharacters", lambda e: set_seeded(e, {"default_Seraphina.png": "a" * 64})),
            ("empty sprites dir in seededBCharacters", lambda e: set_seeded(e, {"default_Seraphina.png": "a" * 64, "Seraphina": {}})),
            ("nested dict in sprites", lambda e: set_seeded(e, {"default_Seraphina.png": "a" * 64, "Seraphina": {"sub": {"x.png": "b" * 64}}})),
            ("missing sprite in life2 oracle", lambda e: e[4]["oracle"]["bCharacters"]["Seraphina"].pop("sprite_01.png")),
            ("seeded avatar collides with synthetic", lambda e: e[2]["seededBCharacters"].update({launcher.W1_AVATAR_SHARED: "a" * 64})),
            ("bad shutdown", lambda e: e[4].update({"shutdown": "SIGKILL"})),
            ("wrong complete pin", lambda e: e[5].update({"entrySha256": launcher.PLUGIN_SHA})),
        )
        for label, fn in bad_cases:
            with self.subTest(case=label):
                p, raw = mutated(fn)
                self.assertIsNotNone(launcher.interpret_events(raw, p)[1])

        # Exact expected_seeded comparison rejects missing or altered sprite even when shape is valid.
        for label, fn in (
            ("missing one sprite vs expected_seeded",
             lambda e: set_seeded(e, {
                 "default_Seraphina.png": "a" * 64,
                 "Seraphina": {k: v for k, v in e[2]["seededBCharacters"]["Seraphina"].items() if k != "sprite_28.png"},
             })),
            ("altered sprite digest vs expected_seeded",
             lambda e: set_seeded(e, {
                 "default_Seraphina.png": "a" * 64,
                 "Seraphina": {**e[2]["seededBCharacters"]["Seraphina"], "sprite_01.png": "f" * 64},
             })),
        ):
            with self.subTest(case=label):
                p, raw = mutated(fn)
                self.assertIsNotNone(launcher.interpret_events(raw, p, expected_seeded=expected_seeded)[1])

        # Worst-case W1 structured failure stream (lifetime 1 + stopped + failure with
        # maximal startupDiagnostics + lifecycle + storeInventory + uncertainMutation)
        # must stay strictly within launcher.STREAM_LIMIT.
        import supervisor

        r_fd, w_fd = os.pipe()
        pipe = os.fdopen(r_fd, "rb")
        worst_log = supervisor.ServerLog(pipe)
        try:
            os.write(w_fd, b"Node version: v24.22.3\nError: EROFS: read-only file system, open '/st/x'\n")
            os.write(w_fd, ('"' + "\u2603\\").encode("utf-8") * 2000)
        finally:
            os.close(w_fd)
            worst_log.reader.join(timeout=5)
            pipe.close()
        worst_details = {
            "step": "aPostRestartMutate",
            "uncertainMutation": True,
            "diagnostics": worst_log.diagnostics(),
            "lifecycle": {
                "alreadyExited": False, "sigtermSent": True, "forcedKill": True, "exitCode": -9,
                "gracefulShutdown": False, "logReaderClosed": True, "pipeClosed": True,
                "portReleased": False, "processScopeClean": False, "cleanupOk": False,
                "cleanupFailures": ["SillyTavern failed to exit after SIGTERM"],
            },
            "storeInventory": {
                supervisor.USER_A: {
                    "entries": ["cards"],
                    "cards": {
                        events[2]["ids"]["aCardId"]: {"state.json": {"size": 512, "mode": 0o600},
                                                      supervisor.W1_RESIDUE_NAME: {"size": 31, "mode": 0o600}},
                        events[2]["ids"]["aCloneId"]: {"state.json": {"size": 512, "mode": 0o600}},
                    },
                },
                supervisor.USER_B: {
                    "entries": ["cards"],
                    "cards": {events[2]["ids"]["bCardId"]: {"state.json": {"size": 512, "mode": 0o600}}},
                },
            },
        }
        worst_stream = enc(events[:4] + [
            {"event": "failure", "phase": "w1-lifetime-2",
             "reason": "uncertain mutator outcome at aPostRestartMutate (timeout/transport error); no retry",
             **worst_details},
        ])
        self.assertLess(len(worst_stream), launcher.STREAM_LIMIT)
        parsed_events, parsed_failure = launcher.interpret_events(worst_stream, probe)
        self.assertEqual(len(parsed_events), 5)
        self.assertEqual(parsed_events[-1]["event"], "failure")
        self.assertIsNotNone(parsed_failure)
