"""Boundary checks and a G5-compatible read-only suite inside Bubblewrap."""

import base64
from contextlib import contextmanager
import ctypes
import errno
import hashlib
import http.cookiejar
import json
import os
from pathlib import Path
import re
import signal
import socket
import stat
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

NODE = "/usr/bin/node"
NODE_VERSION = "v24.22.3"
NAMESPACES = ("user", "pid", "ipc", "uts", "net", "mnt")
ENV = {
    "PATH": "/usr/bin",
    "HOME": "/work/home",
    "TMPDIR": "/tmp",
    "LANG": "C.UTF-8",
    "LC_ALL": "C.UTF-8",
    "XDG_CONFIG_HOME": "/work/home/.config",
    "XDG_CACHE_HOME": "/work/home/.cache",
    "XDG_DATA_HOME": "/work/home/.local/share",
    "XDG_STATE_HOME": "/work/home/.local/state",
    "XDG_RUNTIME_DIR": "/work/runtime",
}
DEVICES = {"null": (1, 3), "zero": (1, 5), "full": (1, 7),
           "random": (1, 8), "urandom": (1, 9), "tty": (5, 0)}
PROC_COVERS = ("/proc/sys", "/proc/sysrq-trigger", "/proc/irq", "/proc/bus")
ALIASES = {"bin": "usr/bin", "lib": "usr/lib", "lib64": "usr/lib"}
PLUGIN = Path("/st/plugins/chromatic-hub/index.mjs")
ENTRY_SHA = "605c596fa191a382d8ae4e59608319183bd115df3c2536942830d054d6e7c908"
LOCK_SHA = "5ee4095a82d2b326e30290480b33529553cba60d2f418bc086ed3c08d874d888"
SERVER_SHA = "cf0bf95e2172de47dccbc194d7aaefa7546774ad86cc4a49dcecdb97c4d3f58a"
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")
PNG_SHA = "431ced6916a2a21a156e38701afe55bbd7f88969fbbfc56d7fe099d47f265460"
AVATAR = "G6_Disposable.png"
PORT = 18765
ADDR = ("127.0.0.1", PORT)
API = "/api/plugins/chromatic-hub/v1/"
STARTUP_SECONDS = 300
REQUEST_SECONDS = 10
STOP_SECONDS = 15
LOG_LIMIT = 8 * 1024**2
LOG_TOKEN_MARKERS = (b"erofs", b"eacces", b"enospc")
LOG_PHRASE_MARKERS = (
    b"read-only file system",
    b"plugin loading failed",
    b"a critical error has occurred",
    b"uncaught exception",
)
LOG_TOKEN_RE = re.compile(rb"(?<![a-z0-9_])(?:erofs|eacces|enospc)(?![a-z0-9_])")
SCAN_TAIL_LIMIT = 64
DIAG_HEAD_LIMIT = 1536
DIAG_TAIL_LIMIT = 2048
DIAG_MATCH_BEFORE = 512
DIAG_MATCH_AFTER = 2048
DIAG_HEAD_JSON_LIMIT = 3072
DIAG_MATCH_JSON_LIMIT = 5120
DIAG_TAIL_JSON_LIMIT = 4096

ANSI_RE = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\-_])")
CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
PEM_KEY_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|$)"
)
URL_CREDS_RE = re.compile(r"([a-zA-Z][a-zA-Z0-9+.-]*://)([^\s/@\"'<>`]+@)")
HEADER_SECRET_RE = re.compile(
    r"(?im)(?<![A-Za-z0-9_.-])(['\"]?(?:authorization|proxy-authorization|cookie|set-cookie|x-csrf-token|x-api-key)['\"]?\s*:\s*)[^\r\n]+"
)
AUTH_SCHEME_RE = re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,}")
SESSION_COOKIE_RE = re.compile(r"(?i)\b(session-[0-9a-f]{8}(?:\.sig)?)\s*=\s*[^\s;,\"'}\])]+")
SENSITIVE_KEY = (
    r"(?:sillytavern_)?"
    r"(?:cookie[-_]?secret|csrf[-_]?(?:secret|token)|session[-_]?(?:secret|token|id)"
    r"|api[-_]?key(?:_[a-z0-9_]+)?|access[-_]?(?:key|token)|refresh[-_]?token"
    r"|auth[-_]?token|private[-_]?key|key[-_]?passphrase|passphrase"
    r"|password|passwd|secret(?:[-_]?key)?|token|salt)"
)
KV_SECRET_RE = re.compile(
    rf"(?i)(?<![A-Za-z0-9_.-])(['\"]?{SENSITIVE_KEY}['\"]?\s*[:=]\s*)"
    r"(?:\"(?:\\.|[^\"\\\r\n])*\"|'(?:\\.|[^'\\\r\n])*'|[^\s,;\r\n}\])]+)"
)
TOKEN_PREFIX_RE = re.compile(r"\b(?:sk-[A-Za-z0-9_-]{16,}|ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16})\b")


class CheckFailed(Exception):
    """Fixed diagnostic with optional bounded structured failure metadata."""

    def __init__(self, message, **details):
        super().__init__(message)
        self.details = details


def require(condition, message):
    if not condition:
        raise CheckFailed(message)


def emit(event, **fields):
    print(json.dumps({"event": event, **fields}, sort_keys=True), flush=True)


def digest(path):
    with open(path, "rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def identity(path):
    info = os.stat(path, follow_symlinks=False)
    require(stat.S_ISDIR(info.st_mode), "bound input is not a directory")
    return [info.st_dev, info.st_ino]


def assess_mounts(lines):
    dev_paths = {"/dev/" + name for name in DEVICES}
    slave_paths = {"/usr", "/st"} | dev_paths
    mounts = {}
    for line in lines.splitlines():
        before, after = line.split(" - ", 1)
        fields = before.split()
        device, root, path, options = fields[2:6]
        fs, _, super_options = after.split()
        require(path not in mounts, "stacked mount")
        propagation = [
            field for field in fields[6:]
            if field == "unbindable" or field.startswith(("shared:", "master:", "propagate_from:"))
        ]
        require(not propagation or (
            path in slave_paths
            and all(field.startswith(("master:", "propagate_from:")) for field in propagation)
            and any(field.startswith("master:") for field in propagation)
        ), "unexpected mount propagation")
        mounts[path] = (device, root, fs, set(options.split(",")), set(super_options.split(",")), propagation)

    base = {"/", "/usr", "/st", "/supervisor.py", "/work", "/tmp", "/proc", "/dev", "/dev/pts"}
    require(base | dev_paths <= mounts.keys() <= base | dev_paths | set(PROC_COVERS),
            "unexpected or missing sandbox mount")

    def check(path, flags, fs=None, root=None):
        _, mount_root, kind, options, _, _ = mounts[path]
        require(flags <= options and (fs is None or fs == kind) and (root is None or root == mount_root),
                f"unexpected mount properties at {path}")

    readonly = {"ro", "nosuid", "nodev"}
    check("/", readonly, "tmpfs")
    check("/usr", readonly)
    check("/st", readonly)
    check("/supervisor.py", readonly, "tmpfs")
    check("/proc", {"rw", "nosuid", "nodev", "noexec"}, "proc", "/")
    check("/dev", {"rw", "nosuid", "nodev"}, "tmpfs", "/")
    check("/dev/pts", {"rw", "nosuid", "noexec"}, "devpts", "/")
    for path in dev_paths:
        require(mounts[path][2] in {"devtmpfs", "tmpfs"}, "unexpected backing for a device node")
        check(path, {"nosuid"}, root=path.removeprefix("/dev"))
    for path in set(PROC_COVERS) & mounts.keys():
        check(path, readonly | {"noexec"}, "proc", path.removeprefix("/proc"))
    for path, size in (("/work", "size=2097152k"), ("/tmp", "size=524288k")):
        check(path, {"rw", "nosuid", "nodev"}, "tmpfs", "/")
        require(size in mounts[path][4], f"unexpected tmpfs size at {path}")
    require(len({mounts[p][0] for p in ("/", "/work", "/tmp", "/dev")}) == 4,
            "disposable filesystems are not distinct")
    return {path: {"fs": fs, "options": sorted(options), "propagation": propagation}
            for path, (_, _, fs, options, _, propagation) in sorted(mounts.items())}


def process_scope():
    require(os.getpid() == 2 and os.getppid() == 1 and os.getsid(0) == 1,
            "unexpected PID namespace or session layout")
    require({name for name in os.listdir("/proc") if name.isdecimal()} == {"1", "2"},
            "unexpected process in sandbox")


def check_descriptors():
    for name in os.listdir("/proc/self/fd"):
        fd = int(name)
        if fd <= 2:
            continue
        try:
            os.fstat(fd)
        except OSError as error:
            if error.errno == errno.EBADF:  # os.listdir's transient directory descriptor
                continue
            raise
        raise CheckFailed("unexpected inherited descriptor")
    stdin, out, err = (os.fstat(fd) for fd in (0, 1, 2))
    require(stat.S_ISCHR(stdin.st_mode) and stdin.st_rdev == os.makedev(*DEVICES["null"])
            and stat.S_ISFIFO(out.st_mode) and stat.S_ISFIFO(err.st_mode)
            and out.st_ino != err.st_ino and not any(os.isatty(fd) for fd in (0, 1, 2)),
            "unexpected standard streams")


def check_privileges():
    require(os.getresuid() == os.getresgid() == (1000, 1000, 1000), "unexpected mapped UID or GID")
    status = dict(line.split(":", 1) for line in Path("/proc/self/status").read_text().splitlines()
                  if ":" in line)
    caps = ("CapInh", "CapPrm", "CapEff", "CapBnd", "CapAmb")
    require(all(int(status[key], 16) == 0 for key in caps) and status["NoNewPrivs"].strip() == "1",
            "unexpected process privileges")
    libc = ctypes.CDLL(None, use_errno=True)
    unshare_result = libc.unshare(0x10000000)  # Linux CLONE_NEWUSER
    require(unshare_result == -1 and ctypes.get_errno() in (errno.EPERM, errno.ENOSPC, errno.EUSERS),
            "nested user namespace was not denied")


def check_layout(probe):
    require(os.getcwd() == "/work" and socket.gethostname() == "chromatic-g6",
            "unexpected sandbox working directory or hostname")
    layout = {"usr", "st", "supervisor.py", "work", "tmp", "proc", "dev"} | ALIASES.keys()
    require(set(os.listdir("/")) == layout, "unexpected sandbox root entries")
    for alias, target in ALIASES.items():
        require(os.readlink("/" + alias) == target, "unexpected system alias")
    for name, ids in DEVICES.items():
        info = os.stat("/dev/" + name, follow_symlinks=False)
        require(stat.S_ISCHR(info.st_mode) and info.st_rdev == os.makedev(*ids),
                "unexpected virtual device")
    require(not os.path.lexists("/dev/console"), "host console is present")
    try:
        fd = os.open("/dev/tty", os.O_RDONLY | os.O_NOCTTY | os.O_NONBLOCK)
    except OSError as error:
        require(error.errno == errno.ENXIO, "controlling terminal probe failed")
    else:
        os.close(fd)
        raise CheckFailed("controlling terminal is present")
    require(identity("/st") == probe["stage"] and identity("/usr") == probe["usr"],
            "mounted directory identity differs")
    require(digest(PLUGIN) == ENTRY_SHA and digest("/st/package-lock.json") == LOCK_SHA
            and digest("/st/server.js") == SERVER_SHA, "pinned staged files differ inside sandbox")
    require(digest("/supervisor.py") == probe["supervisorSha256"], "mounted supervisor hash differs")


def check_filesystem(canary):
    try:
        os.stat(canary)
    except (FileNotFoundError, NotADirectoryError):
        pass
    else:
        raise CheckFailed("synthetic host canary is reachable")
    name = ".chromatic-g6-probe-" + os.urandom(16).hex()
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    try:
        fd = os.open("/st/" + name, flags, 0o600)
    except OSError as error:
        require(error.errno == errno.EROFS, "staged source probe did not return EROFS")
    else:
        os.close(fd)
        raise CheckFailed("staged source accepted a create; retain the synthetic probe")
    for root, expected_size in (("/work", 2 * 1024**3), ("/tmp", 512 * 1024**2)):
        volume = os.statvfs(root)
        require(volume.f_frsize * volume.f_blocks == expected_size, "tmpfs capacity differs")
        location = root + "/" + name
        os.close(os.open(location, flags, 0o600))
        os.unlink(location)


def check_loopback():
    require([name for _, name in socket.if_nameindex()] == ["lo"], "network has non-loopback interfaces")
    with socket.socket(socket.AF_INET) as server:
        server.settimeout(2)
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        with socket.create_connection(server.getsockname(), timeout=2) as client:
            conn, _ = server.accept()
            with conn:
                conn.settimeout(2)
                client.sendall(b"G")
                require(conn.recv(1) == b"G", "internal loopback is unusable")


def check_boundary(probe):
    namespaces = {name: os.readlink(f"/proc/self/ns/{name}") for name in NAMESPACES}
    require(all(value != probe["namespaces"][name] for name, value in namespaces.items()),
            "host namespace carried into sandbox")
    # Bubblewrap sets PWD after applying --clearenv and --setenv.
    require(dict(os.environ) == (ENV | {"PWD": "/work"}), "sandbox environment differs from fixed allowlist")
    process_scope()
    check_descriptors()
    check_privileges()
    mounts = assess_mounts(Path("/proc/self/mountinfo").read_text())
    check_layout(probe)
    check_filesystem(probe["canary"])
    check_loopback()
    emit("boundary", namespaces=namespaces, mounts=mounts, stage=probe["stage"], usr=probe["usr"],
         lockSha256=LOCK_SHA, entrySha256=ENTRY_SHA, supervisorSha256=probe["supervisorSha256"],
         canaryInaccessible=True, sourceCreateErrno=errno.EROFS, loopback=True)


def verify_node(expected_sha):
    require(digest(NODE) == expected_sha, "Node runtime hash differs inside sandbox")
    result = subprocess.run([NODE, "--version"], stdin=subprocess.DEVNULL, capture_output=True,
                            env=ENV, check=False, timeout=10, close_fds=True)
    require(result.returncode == 0 and not result.stderr and result.stdout.strip() == NODE_VERSION.encode(),
            "unexpected Node version")
    emit("node", version=NODE_VERSION, sha256=expected_sha)


def prepare_roots():
    os.umask(0o077)
    for env in ("HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME",
                "XDG_STATE_HOME", "XDG_RUNTIME_DIR"):
        Path(ENV[env]).mkdir(parents=True, exist_ok=False)
    roots = {}
    for label, multi in (("single", False), ("multi", True)):
        root = Path("/work/data") / label
        fixture = fixture_path(root)
        fixture.parent.mkdir(parents=True)
        fixture.write_bytes(PNG)
        config = Path("/work/config") / (label + ".yaml")
        config.parent.mkdir(exist_ok=True)
        # JSON objects are YAML mappings. SillyTavern loads this through its ordinary config parser.
        config.write_text(json.dumps({
            "listen": False,
            "listenAddress": {"ipv4": "127.0.0.1"},
            "protocol": {"ipv4": True, "ipv6": False},
            "port": PORT,
            "browserLaunch": {"enabled": False},
            "enableServerPlugins": True,
            "enableServerPluginsAutoUpdate": False,
            "enableUserAccounts": multi,
            "disableCsrfProtection": False,
            "enableCorsProxy": False,
            "requestProxy": {"enabled": False},
            "whitelistMode": True,
            "whitelist": ["127.0.0.1"],
            "whitelistDockerHosts": False,
            "skipContentCheck": True,
            "extensions": {"autoUpdate": False},
        }), encoding="utf-8")
        check_integrity(root)
        roots[label] = (root, config)
    return roots


def fixture_path(root):
    return root / "default-user" / "characters" / AVATAR


def check_integrity(root):
    fixture = fixture_path(root)
    info = fixture.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_size == len(PNG) and digest(fixture) == PNG_SHA,
            "synthetic PNG changed")
    require({item.name for item in fixture.parent.iterdir()} == {AVATAR},
            "unexpected card in synthetic characters directory")
    for _, dirs, files in os.walk(root, onerror=raise_error):
        require("chromaticHub" not in dirs and "chromaticHub" not in files, "sidecar path appeared")
    require(digest(PLUGIN) == ENTRY_SHA, "shipping entrypoint changed")
    return {"pngSha256": PNG_SHA, "sidecarAbsent": True, "entrySha256": ENTRY_SHA}


def raise_error(error):
    raise error


def sanitize_excerpt(raw_bytes):
    """Decode startup bytes, strip terminal escapes/control chars, and redact sensitive values."""
    text = raw_bytes.decode("utf-8", errors="replace")
    text = ANSI_RE.sub("", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = CONTROL_RE.sub(" ", text)
    text = PEM_KEY_RE.sub("[REDACTED_PRIVATE_KEY]", text)
    text = URL_CREDS_RE.sub(r"\1[REDACTED]@", text)
    text = HEADER_SECRET_RE.sub(r"\1[REDACTED]", text)
    text = AUTH_SCHEME_RE.sub(r"\1 [REDACTED]", text)
    text = SESSION_COOKIE_RE.sub(r"\1=[REDACTED]", text)
    text = KV_SECRET_RE.sub(r"\1[REDACTED]", text)
    text = TOKEN_PREFIX_RE.sub("[REDACTED]", text)
    return text


def trim_for_json(text, max_json_bytes, *, keep_tail=False):
    """Bound text so json.dumps(text) fits within max_json_bytes ASCII bytes."""
    if len(json.dumps(text).encode("ascii")) <= max_json_bytes:
        return text, False
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        candidate = text[len(text) - mid:] if keep_tail else text[:mid]
        if len(json.dumps(candidate).encode("ascii")) <= max_json_bytes:
            lo = mid
        else:
            hi = mid - 1
    return (text[len(text) - lo:] if keep_tail else text[:lo]), True


def covers_stream(total, intervals):
    if total == 0:
        return True
    covered = 0
    for start, end in sorted(intervals):
        if start > covered:
            return False
        if end > covered:
            covered = end
    return covered >= total


def is_ident_byte(value):
    return (48 <= value <= 57) or (65 <= value <= 90) or (97 <= value <= 122) or value == 95


class ServerLog:
    """Drain continuously with fixed-budget startup diagnostics and fail-closed limits."""

    def __init__(self, pipe):
        self.pipe = pipe
        self._fd = pipe.fileno()
        self._lock = threading.Lock()
        self.length = 0
        self.failure = None
        self.log_limit_exceeded = False
        self.pipe_error = False
        self.matched_marker = None
        self.matched_offset = None
        self._capture_open = True
        self._startup_capture_stopped = False
        self._head = bytearray()
        self._tail = bytearray()
        self._pre_match = bytearray()
        self._match_context = bytearray()
        self._match_context_start = None
        self._match_after_remaining = 0
        self._scan_tail = b""
        self._scan_prev_ident = False
        self.reader = threading.Thread(target=self.read, daemon=True)
        self.reader.start()

    def _consume(self, block, *, eof=False):
        with self._lock:
            block_start = self.length
            self.length += len(block)
            if self.length > LOG_LIMIT:
                self.log_limit_exceeded = True
                self.failure = "SillyTavern log limit exceeded"

            prev_scan_len = len(self._scan_tail)
            scan = self._scan_tail + block.lower()

            best_pos = None
            best_marker = None
            for match in LOG_TOKEN_RE.finditer(scan):
                if match.end() < prev_scan_len:
                    continue
                if match.start() == 0 and self._scan_prev_ident:
                    continue
                if not eof and match.end() == len(scan):
                    continue
                best_pos = match.start()
                best_marker = match.group(0)
                break

            if not eof:
                for marker in LOG_PHRASE_MARKERS:
                    pos = scan.find(marker)
                    if pos != -1 and (best_pos is None or pos < best_pos):
                        best_pos = pos
                        best_marker = marker

            if len(scan) > SCAN_TAIL_LIMIT:
                self._scan_prev_ident = is_ident_byte(scan[-SCAN_TAIL_LIMIT - 1])
            self._scan_tail = scan[-SCAN_TAIL_LIMIT:]

            first_match = best_marker is not None and self.matched_marker is None
            if best_marker is not None:
                if self.failure is None:
                    self.failure = "SillyTavern reported a startup, plugin or filesystem error"
                if first_match:
                    self.matched_marker = best_marker.decode("ascii")
                    self.matched_offset = block_start - prev_scan_len + best_pos

            if not self._capture_open:
                return

            if block:
                if len(self._head) < DIAG_HEAD_LIMIT:
                    self._head.extend(block[:DIAG_HEAD_LIMIT - len(self._head)])

                if len(block) >= DIAG_TAIL_LIMIT:
                    self._tail[:] = block[-DIAG_TAIL_LIMIT:]
                else:
                    self._tail.extend(block)
                    if len(self._tail) > DIAG_TAIL_LIMIT:
                        del self._tail[:-DIAG_TAIL_LIMIT]

            if first_match:
                combined = bytes(self._pre_match) + block
                combined_start = block_start - len(self._pre_match)
                rel_pos = self.matched_offset - combined_start
                ctx_start = max(0, rel_pos - DIAG_MATCH_BEFORE)
                ctx_end = min(len(combined), rel_pos + DIAG_MATCH_AFTER)
                self._match_context[:] = combined[ctx_start:ctx_end]
                self._match_context_start = combined_start + ctx_start
                self._match_after_remaining = max(0, DIAG_MATCH_AFTER - (ctx_end - rel_pos))
                self._pre_match.clear()
            elif block and self.matched_marker is None:
                pre_limit = DIAG_MATCH_BEFORE + SCAN_TAIL_LIMIT
                if len(block) >= pre_limit:
                    self._pre_match[:] = block[-pre_limit:]
                else:
                    self._pre_match.extend(block)
                    if len(self._pre_match) > pre_limit:
                        del self._pre_match[:-pre_limit]
            elif block and self._match_after_remaining > 0:
                take = min(len(block), self._match_after_remaining)
                self._match_context.extend(block[:take])
                self._match_after_remaining -= take

    def read(self):
        try:
            while block := os.read(self._fd, 8192):
                self._consume(block)
        except OSError:
            with self._lock:
                self.pipe_error = True
                if self.failure is None:
                    self.failure = "SillyTavern log pipe failed"
        else:
            self._consume(b"", eof=True)

    def stop_startup_capture(self):
        """Stop retaining startup text before HTTP requests begin."""
        with self._lock:
            if self.failure is not None:
                return
            self._capture_open = False
            self._startup_capture_stopped = True
            self._head.clear()
            self._tail.clear()
            self._pre_match.clear()
            self._match_context.clear()
            self._match_context_start = None
            self._match_after_remaining = 0

    def current_failure(self):
        with self._lock:
            return self.failure

    def check(self):
        failure = self.current_failure()
        require(failure is None, failure)

    def diagnostics(self):
        with self._lock:
            total = self.length
            raw_head = bytes(self._head)
            raw_tail = bytes(self._tail)
            raw_match = bytes(self._match_context) if self._match_context_start is not None else None
            match_start = self._match_context_start
            matched_marker = self.matched_marker
            matched_offset = self.matched_offset
            log_limit_exceeded = self.log_limit_exceeded
            pipe_error = self.pipe_error
            capture_stopped = self._startup_capture_stopped
            log_failure = self.failure

        intervals = []
        trimmed = False
        if capture_stopped:
            head_text = ""
            tail_text = ""
            match_text = None
        else:
            if raw_head:
                intervals.append((0, len(raw_head)))
            if raw_tail:
                intervals.append((total - len(raw_tail), total))
            if raw_match is not None and match_start is not None:
                intervals.append((match_start, match_start + len(raw_match)))

            head_text, head_trimmed = trim_for_json(sanitize_excerpt(raw_head), DIAG_HEAD_JSON_LIMIT)
            tail_text, tail_trimmed = trim_for_json(sanitize_excerpt(raw_tail), DIAG_TAIL_JSON_LIMIT, keep_tail=True)
            if raw_match is not None:
                match_text, match_trimmed = trim_for_json(sanitize_excerpt(raw_match), DIAG_MATCH_JSON_LIMIT)
            else:
                match_text, match_trimmed = None, False
            trimmed = head_trimmed or tail_trimmed or match_trimmed

        return {
            "totalBytes": total,
            "logLimitBytes": LOG_LIMIT,
            "logLimitExceeded": log_limit_exceeded,
            "pipeError": pipe_error,
            "startupCaptureStopped": capture_stopped,
            "matchedMarker": matched_marker,
            "matchedOffset": matched_offset,
            "logFailure": log_failure,
            "excerptOmitted": trimmed or not covers_stream(total, intervals),
            "head": head_text,
            "matchContext": match_text,
            "tail": tail_text,
        }


def listeners():
    bound = set()
    for name in ("tcp", "tcp6"):
        path = Path("/proc/net") / name
        try:
            table = path.read_text()
        except FileNotFoundError:
            if name == "tcp6":
                continue
            raise
        for line in table.splitlines()[1:]:
            fields = line.split()
            if fields[3] == "0A":
                bound.add((name, fields[1]))
    return bound


def port_released():
    require(not listeners(), "unexpected listener remains in sandbox")
    with socket.socket(socket.AF_INET) as client:
        client.settimeout(2)
        require(client.connect_ex(ADDR) == errno.ECONNREFUSED, "SillyTavern port was not released")


def wait_ready(proc, log):
    deadline = time.monotonic() + STARTUP_SECONDS
    expected = {("tcp", f"0100007F:{PORT:04X}")}
    while time.monotonic() < deadline:
        log.check()
        if proc.poll() is not None:
            log.reader.join(timeout=2)
            log.check()
            raise CheckFailed("SillyTavern exited before readiness")
        bound = listeners()
        if bound:
            require(bound == expected, "unexpected SillyTavern listening address")
            log.check()
            return
        time.sleep(0.1)
    raise CheckFailed("SillyTavern startup timed out")


def stop_server(proc):
    """Stop SillyTavern safely and return structured termination observations."""
    info = {
        "alreadyExited": False,
        "sigtermSent": False,
        "forcedKill": False,
        "exitCode": None,
        "graceful": False,
        "error": None,
    }
    code = proc.poll()
    if code is not None:
        info["alreadyExited"] = True
        info["exitCode"] = code
        return info

    try:
        proc.terminate()
        info["sigtermSent"] = True
    except ProcessLookupError:
        info["alreadyExited"] = True
        try:
            info["exitCode"] = proc.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            info["error"] = "failed to reap exited SillyTavern process"
        return info
    except OSError as error:
        info["error"] = f"failed to send SIGTERM (errno={error.errno})"
        return info

    try:
        code = proc.wait(timeout=STOP_SECONDS)
        info["exitCode"] = code
        info["graceful"] = code == 0
        return info
    except subprocess.TimeoutExpired:
        info["forcedKill"] = True
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        except OSError as error:
            info["error"] = f"failed to send SIGKILL to process group (errno={error.errno})"
            return info
        try:
            info["exitCode"] = proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            info["error"] = "SillyTavern process did not exit after SIGKILL"
        except OSError as error:
            info["error"] = f"failed to wait after SIGKILL (errno={error.errno})"
        return info
    except OSError as error:
        info["error"] = f"failed to wait after SIGTERM (errno={error.errno})"
        return info


def terminate_server(proc):
    return stop_server(proc)["graceful"]


def observe_cleanup(proc, log):
    """Stop SillyTavern and observe cleanup properties independently of log.check()."""
    cleanup_failures = []
    stop = stop_server(proc)
    if stop["error"] is not None:
        cleanup_failures.append(stop["error"])
    if stop["forcedKill"]:
        cleanup_failures.append("SillyTavern required forced termination (SIGKILL)")

    log.reader.join(timeout=5)
    log_reader_closed = not log.reader.is_alive()
    if not log_reader_closed:
        cleanup_failures.append("SillyTavern log did not close")

    pipe_closed = False
    try:
        proc.stdout.close()
        pipe_closed = True
    except OSError as error:
        cleanup_failures.append(f"SillyTavern log pipe close failed (errno={error.errno})")

    try:
        port_released()
        port_ok = True
    except CheckFailed as error:
        port_ok = False
        cleanup_failures.append(str(error))
    except OSError as error:
        port_ok = None
        cleanup_failures.append(f"port-release check could not be performed (errno={error.errno})")

    try:
        process_scope()
        scope_ok = True
    except CheckFailed as error:
        scope_ok = False
        cleanup_failures.append(str(error))
    except OSError as error:
        scope_ok = None
        cleanup_failures.append(f"process-scope check could not be performed (errno={error.errno})")

    return {
        "alreadyExited": stop["alreadyExited"],
        "sigtermSent": stop["sigtermSent"],
        "forcedKill": stop["forcedKill"],
        "exitCode": stop["exitCode"],
        "gracefulShutdown": stop["graceful"],
        "logReaderClosed": log_reader_closed,
        "pipeClosed": pipe_closed,
        "portReleased": port_ok,
        "processScopeClean": scope_ok,
        "cleanupOk": not cleanup_failures,
        "cleanupFailures": cleanup_failures,
    }


@contextmanager
def server(root, config, enabled, failure_details=None):
    process_scope()
    port_released()
    check_descriptors()
    env = dict(ENV)
    if enabled:
        env["CHROMATIC_HUB_HTTP_ENABLED"] = "1"
    proc = subprocess.Popen([NODE, "/st/server.js", "--configPath", str(config), "--dataRoot", str(root)],
                            cwd="/st", env=env, close_fds=True, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
    log = ServerLog(proc.stdout)
    primary_exc = None
    startup_completed = False
    try:
        wait_ready(proc, log)
        log.stop_startup_capture()
        log.check()
        startup_completed = True
        yield
    except BaseException as error:
        primary_exc = error
        raise
    finally:
        lifecycle = observe_cleanup(proc, log)
        log_failure = log.current_failure()
        diag = log.diagnostics() if (not startup_completed or log_failure is not None) else None
        if primary_exc is not None:
            if failure_details is not None:
                failure_details["lifecycle"] = lifecycle
                if diag is not None:
                    failure_details["diagnostics"] = diag
            if isinstance(primary_exc, CheckFailed):
                primary_exc.details["lifecycle"] = lifecycle
                if diag is not None:
                    primary_exc.details["diagnostics"] = diag
        else:
            shutdown_error = None
            if not lifecycle["logReaderClosed"]:
                shutdown_error = "SillyTavern log did not close"
            elif log_failure is not None:
                shutdown_error = log_failure
            elif not lifecycle["gracefulShutdown"]:
                shutdown_error = "SillyTavern did not exit gracefully after SIGTERM"
            elif (lifecycle["portReleased"] is not True
                  or lifecycle["processScopeClean"] is not True
                  or not lifecycle["pipeClosed"]):
                shutdown_error = (
                    lifecycle["cleanupFailures"][0]
                    if lifecycle["cleanupFailures"]
                    else "SillyTavern cleanup check failed"
                )
            if shutdown_error is not None:
                extra = {"lifecycle": lifecycle}
                if diag is not None:
                    extra["diagnostics"] = diag
                if failure_details is not None:
                    failure_details.update(extra)
                raise CheckFailed(shutdown_error, **extra)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def deadline_exceeded(_signal, _frame):
    raise CheckFailed("HTTP request timed out")


class Client:
    def __init__(self):
        self.cookies = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}), urllib.request.HTTPCookieProcessor(self.cookies), NoRedirect()
        )
        self.token = None

    def request(self, path, body=None, *, csrf="valid"):
        headers = {"Accept": "application/json", "Connection": "close"}
        if body is not None:
            headers["Content-Type"] = "application/json"
            if csrf == "valid":
                require(self.token is not None, "no CSRF token in this client session")
                headers["X-CSRF-Token"] = self.token
            elif csrf == "invalid":
                headers["X-CSRF-Token"] = "invalid-g6-token"
        request = urllib.request.Request(f"http://127.0.0.1:{PORT}" + path,
                                         data=None if body is None else json.dumps(body).encode(),
                                         headers=headers)
        previous = signal.signal(signal.SIGALRM, deadline_exceeded)
        signal.setitimer(signal.ITIMER_REAL, REQUEST_SECONDS)
        try:
            try:
                response = self.opener.open(request, timeout=REQUEST_SECONDS)
            except urllib.error.HTTPError as error:
                response = error
            with response:
                content = response.read(65537)
                require(len(content) <= 65536, "HTTP response exceeds evidence limit")
                return response.status, response.headers, content
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, previous)

    def obtain_token(self):
        status, _, content = self.request("/csrf-token")
        require(status == 200, "CSRF token endpoint failed")
        data = json.loads(content)
        token = data.get("token") if isinstance(data, dict) else None
        require(isinstance(token, str) and len(token) >= 16 and bool(list(self.cookies)),
                "missing legitimate CSRF token or session")
        self.token = token


def expect(label, response, expected_status, expected_json=None, *, no_store=False):
    status, headers, content = response
    require(status == expected_status, f"{label} returned HTTP {status}, expected {expected_status}")
    observed = {"status": status}
    if expected_json is not None:
        data = json.loads(content)
        require(isinstance(data, dict) and all(data.get(key) == value for key, value in expected_json.items()),
                f"{label} returned unexpected JSON")
        value = expected_json.get("value", {})
        if "code" in expected_json:
            observed["code"] = data["code"]
        if "status" in value:
            observed["code"] = data["value"]["status"]
        if "candidates" in value:
            observed["candidateCount"] = len(data["value"]["candidates"])
    if no_store:
        require(headers.get_all("Cache-Control") == ["no-store"], f"{label} lacks Cache-Control no-store")
        observed["noStore"] = True
    return observed


UNBOUND = {"ok": True, "value": {"status": "UNBOUND", "avatar": AVATAR, "recoveryAvailable": False}}
MUTATION_BODIES = {
    "create": {"avatar": AVATAR},
    "mutate": {"cardId": "00000000-0000-4000-8000-000000000001", "avatar": AVATAR,
               "expectedStorageRevision": 1, "expectedRegistryRevision": 1,
               "command": {"type": "remove", "id": "00000000-0000-4000-8000-000000000002"}},
    "rebind": {"cardId": "00000000-0000-4000-8000-000000000001", "fromAvatar": AVATAR,
               "toAvatar": "G6_Other.png", "expectedStorageRevision": 1},
    "clone": {"sourceCardId": "00000000-0000-4000-8000-000000000001", "sourceAvatar": AVATAR,
              "targetAvatar": "G6_Other.png", "expectedSourceStorageRevision": 1},
}


def check_http(case, client):
    client.obtain_token()
    body = {"avatar": AVATAR}
    if case == "disabled":
        return {"resolve": expect("disabled resolve", client.request(API + "resolve", body), 503,
                                  {"ok": False, "code": "HTTP_DISABLED", "recoverable": False})}
    if case == "multi-user":
        anonymous = expect("anonymous resolve", client.request(API + "resolve", body), 403)
        # The pinned ST bootstraps a passwordless default-user in the disposable data root.
        login = expect("default-user login", client.request("/api/users/login", {"handle": "default-user"}),
                       200, {"handle": "default-user"})
        client.obtain_token()
        authenticated = expect("authenticated resolve", client.request(API + "resolve", body), 200,
                               UNBOUND, no_store=True)
        return {"anonymous": anonymous, "login": login, "resolve": authenticated}

    results = {"resolve": expect("enabled resolve", client.request(API + "resolve", body), 200,
                                 UNBOUND, no_store=True)}
    results["recovery-candidates"] = expect(
        "recovery-candidates", client.request(API + "recovery-candidates", body), 200,
        {"ok": True, "value": {"candidates": []}}, no_store=True
    )
    for route, payload in MUTATION_BODIES.items():
        results[route] = expect(route, client.request(API + route, payload), 403,
                                {"ok": False, "code": "WRITES_DISABLED", "recoverable": False})
    for csrf in ("missing", "invalid"):
        results[csrf + "-csrf"] = expect(csrf + " CSRF", client.request(API + "resolve", body, csrf=csrf), 403)
    return results


def run_case(case, root, config, failure_details=None):
    check_integrity(root)
    with server(root, config, enabled=case != "disabled", failure_details=failure_details):
        observed = check_http(case, Client())
    emit("case", name=case, http=observed, integrity=check_integrity(root),
         shutdown="SIGTERM, exit 0, port released")


def stop_requested(_signal, _frame):
    raise CheckFailed("supervisor interrupted")


def main(probe):
    phase = "boundary"
    details = {}
    try:
        check_boundary(probe)
        phase = "runtime"
        verify_node(probe["nodeSha256"])
        phase = "fixture"
        roots = prepare_roots()
        for phase, root in (("disabled", "single"), ("enabled", "single"), ("multi-user", "multi")):
            details = {}
            run_case(phase, *roots[root], failure_details=details)
        require(digest(PLUGIN) == ENTRY_SHA, "shipping entrypoint changed")
        emit("complete", entrySha256=ENTRY_SHA)
        return 0
    except CheckFailed as error:
        failure = str(error)
        details = error.details or details
    except OSError as error:
        failure = f"system operation failed (errno={error.errno})"
    except (ValueError, TypeError, KeyError, subprocess.SubprocessError):
        failure = "invalid or incomplete setup, HTTP or lifecycle evidence"
    emit("failure", phase=phase, reason=failure, **details)
    return 1


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, stop_requested)
    signal.signal(signal.SIGINT, stop_requested)
    sys.exit(main(json.loads(sys.argv[1])))
