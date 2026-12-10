"""Boundary checks and G6 qualification suites inside Bubblewrap."""

import base64
from contextlib import ExitStack, contextmanager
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
W1_ENTRY_SHA = "7adab10b579c01c3b3bfe91c30b8b61ad7e0a16fb6369e3e274cbbc19ee62c66"
LOCK_SHA = "5ee4095a82d2b326e30290480b33529553cba60d2f418bc086ed3c08d874d888"
SERVER_SHA = "cf0bf95e2172de47dccbc194d7aaefa7546774ad86cc4a49dcecdb97c4d3f58a"
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")
PNG_SHA = "431ced6916a2a21a156e38701afe55bbd7f88969fbbfc56d7fe099d47f265460"
AVATAR = "G6_Disposable.png"
USER_A = "default-user"
USER_B = "g6-w1-user-b"
USER_B_NAME = "G6 W1 User B"
W1_AVATAR_SHARED = "G6_W1_Shared.png"
W1_AVATAR_CLONE = "G6_W1_Clone.png"
W1_AVATAR_REBIND = "G6_W1_Rebind.png"
W1_SYNTHETIC_AVATARS = frozenset((W1_AVATAR_SHARED, W1_AVATAR_CLONE, W1_AVATAR_REBIND))
W1_RESIDUE_NAME = ".tmp-0123456789abcdef.tmp"
W1_RESIDUE_BYTES = b'{"synthetic":"g6-w1-residue"}'
ST_CONTENT_DIR = Path("/st/default/content")
ST_SCAFFOLD_DIR = Path("/st/default/scaffold")
MAX_SPRITE_ENTRIES = 256
PLUGIN_ERROR_CODES = frozenset((
    "INVALID_REQUEST", "INVALID_CONTEXT", "INVALID_AVATAR", "INVALID_CARD_ID",
    "CARD_NOT_FOUND", "STATE_NOT_FOUND", "ALREADY_BOUND", "ASSOCIATION_CONFLICT",
    "REVISION_CONFLICT", "STALE_CARD_LOCATOR", "DUPLICATE_NOT_RENAME",
    "STORAGE_UNAVAILABLE", "WRITE_FAILED", "WRITE_UNCERTAIN", "OPERATION_CANCELLED",
    "INVALID_SCHEMA", "BYTE_LIMIT_EXCEEDED", "UNSUPPORTED_VERSION",
    "WRITES_DISABLED", "HTTP_DISABLED", "SERVICE_CLOSING", "SERVICE_BUSY",
    "UNSUPPORTED_MEDIA_TYPE", "MUTATIONS_LOCKED", "INTERNAL_ERROR",
))
DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
FILE_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
STATE_MAX_BYTES = 307200
CHAR_MAX_BYTES = 4 * 1024 * 1024
UUID_V4_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")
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


def entry_sha_for(mode):
    if mode == "read-only":
        return ENTRY_SHA
    if mode == "w1":
        return W1_ENTRY_SHA
    raise CheckFailed("unknown qualification mode")


def check_layout(probe):
    mode = probe.get("mode", "read-only")
    expected_entry = entry_sha_for(mode)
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
    require(digest(PLUGIN) == expected_entry and digest("/st/package-lock.json") == LOCK_SHA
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
    mode = probe.get("mode", "read-only")
    expected_entry = entry_sha_for(mode)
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
    extra = {"mode": mode} if mode != "read-only" else {}
    emit("boundary", namespaces=namespaces, mounts=mounts, stage=probe["stage"], usr=probe["usr"],
         lockSha256=LOCK_SHA, entrySha256=expected_entry, supervisorSha256=probe["supervisorSha256"],
         canaryInaccessible=True, sourceCreateErrno=errno.EROFS, loopback=True, **extra)


def verify_node(expected_sha):
    require(digest(NODE) == expected_sha, "Node runtime hash differs inside sandbox")
    result = subprocess.run([NODE, "--version"], stdin=subprocess.DEVNULL, capture_output=True,
                            env=ENV, check=False, timeout=10, close_fds=True)
    require(result.returncode == 0 and not result.stderr and result.stdout.strip() == NODE_VERSION.encode(),
            "unexpected Node version")
    emit("node", version=NODE_VERSION, sha256=expected_sha)


def init_home_dirs():
    os.umask(0o077)
    for env in ("HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME",
                "XDG_STATE_HOME", "XDG_RUNTIME_DIR"):
        Path(ENV[env]).mkdir(parents=True, exist_ok=False)


def write_st_config(config_path, *, multi):
    config_path.parent.mkdir(exist_ok=True)
    # JSON objects are YAML mappings. SillyTavern loads this through its ordinary config parser.
    config_path.write_text(json.dumps({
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


def prepare_roots():
    init_home_dirs()
    roots = {}
    for label, multi in (("single", False), ("multi", True)):
        root = Path("/work/data") / label
        fixture = fixture_path(root)
        fixture.parent.mkdir(parents=True)
        fixture.write_bytes(PNG)
        config = Path("/work/config") / (label + ".yaml")
        write_st_config(config, multi=multi)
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


@contextmanager
def descriptor(path, flags, *, parent=None, mode=0o777):
    fd = os.open(path, flags, mode, dir_fd=parent)
    try:
        yield fd
    finally:
        os.close(fd)


@contextmanager
def open_dir_nofollow(path):
    parts = str(path).split("/")
    require(parts[0] == "" and all(p not in ("", ".", "..") for p in parts[1:]), "expected canonical dir")
    with ExitStack() as sk:
        fd = sk.enter_context(descriptor("/", DIR_FLAGS))
        for p in parts[1:]:
            fd = sk.enter_context(descriptor(p, DIR_FLAGS, parent=fd))
        yield fd


def stat_fp(i):
    return i.st_dev, i.st_ino, i.st_mode, i.st_nlink, i.st_size, i.st_mtime_ns, i.st_ctime_ns


def read_regular_coherent(dir_fd, name, limit, *, expected_mode=None):
    with descriptor(name, FILE_FLAGS, parent=dir_fd) as fd:
        pre = os.fstat(fd)
        mode = stat.S_IMODE(pre.st_mode)
        require(stat.S_ISREG(pre.st_mode) and pre.st_nlink == 1
                and (expected_mode is None or mode == expected_mode) and pre.st_size <= limit, f"bad file: {name}")
        chunks, total = [], 0
        while blk := os.read(fd, min(65536, limit + 1 - total)):
            total += len(blk)
            require(total <= limit, f"file limit: {name}")
            chunks.append(blk)
        data = b"".join(chunks)
        require(len(data) == pre.st_size and stat_fp(os.fstat(fd)) == stat_fp(pre), f"file changed: {name}")
    return data, hashlib.sha256(data).hexdigest(), (pre.st_dev, pre.st_ino), mode


def write_exclusive_file(dir_fd, name, data, mode=0o600):
    with descriptor(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, parent=dir_fd, mode=mode) as fd:
        os.fchmod(fd, mode)
        view, pos = memoryview(data), 0
        while pos < len(data):
            pos += os.write(fd, view[pos:])
        i = os.fstat(fd)
        require(stat.S_ISREG(i.st_mode) and i.st_nlink == 1, f"bad file: {name}")
        return i.st_dev, i.st_ino


def canonical_state_bytes(st):
    return json.dumps(st, separators=(",", ":"), sort_keys=True, ensure_ascii=False).encode("utf-8")


def make_char(cid, name, desc, aliases):
    return {"aliases": list(aliases), "descriptor": desc, "id": cid, "name": name}


def make_state(cid, av, sr, rr, chars):
    return {"avatar": av, "cardId": cid, "schemaVersion": 1, "storageRevision": sr,
            "registry": {"characters": chars, "revision": rr, "schemaVersion": 1}}


def make_bound_value(st):
    return {"status": "BOUND", **{k: st[k] for k in ("cardId", "avatar", "storageRevision", "registry")}}


def ok_bound(st, chg=None):
    return {"ok": True, **({} if chg is None else {"changed": chg}), "value": make_bound_value(st)}


def _rev_rec(st, **kw):
    return {"status": 200, "storageRevision": st["storageRevision"],
            "registryRevision": st["registry"]["revision"], "noStore": True, **kw}


def mut_body(cid, av, sr, rr, cmd):
    return {"cardId": cid, "avatar": av, "expectedStorageRevision": sr, "expectedRegistryRevision": rr, "command": cmd}


def inspect_sidecar_store(user_root, expected_cards, *, residue=None):
    with open_dir_nofollow(user_root) as ufd:
        if not expected_cards:
            require(residue is None and "chromaticHub" not in os.listdir(ufd), "unexpected sidecar dir")
            return {}
        with descriptor("chromaticHub", DIR_FLAGS, parent=ufd) as hfd, descriptor("cards", DIR_FLAGS, parent=hfd) as cfd:
            require(stat.S_IMODE(os.fstat(hfd).st_mode) == 0o700 and os.listdir(hfd) == ["cards"]
                    and stat.S_IMODE(os.fstat(cfd).st_mode) == 0o700
                    and sorted(os.listdir(cfd)) == sorted(expected_cards), "bad sidecar hierarchy")
            obs = {}
            for cid in sorted(expected_cards):
                require(bool(UUID_V4_RE.fullmatch(cid)), "non-UUID card dir")
                with descriptor(cid, DIR_FLAGS, parent=cfd) as dfd:
                    has_r = residue is not None and residue[0] == cid
                    want = sorted(["state.json", residue[1]]) if has_r else ["state.json"]
                    require(stat.S_IMODE(os.fstat(dfd).st_mode) == 0o700 and sorted(os.listdir(dfd)) == want, "bad card dir")
                    raw, sha_h, di, _ = read_regular_coherent(dfd, "state.json", STATE_MAX_BYTES, expected_mode=0o600)
                    exp = expected_cards[cid]
                    require(raw == canonical_state_bytes(exp) and json.loads(raw.decode("utf-8")) == exp, "state mismatch")
                    if has_r:
                        require(read_regular_coherent(dfd, residue[1], 4096, expected_mode=0o600)[0] == residue[2], "residue changed")
                    obs[cid] = {"sha256": sha_h, "size": len(raw), "devIno": list(di)}
            return obs


def inspect_characters_dir(user_root, expected_entries):
    with open_dir_nofollow(user_root) as ufd, descriptor("characters", DIR_FLAGS, parent=ufd) as cfd:
        require(sorted(os.listdir(cfd)) == sorted(expected_entries), "characters inventory differs")
        observed = {}
        for name in sorted(expected_entries):
            expected = expected_entries[name]
            if isinstance(expected, str):
                require(read_regular_coherent(cfd, name, CHAR_MAX_BYTES)[1] == expected,
                        f"character changed: {name}")
                observed[name] = expected
            elif isinstance(expected, dict):
                with descriptor(name, DIR_FLAGS, parent=cfd) as sfd:
                    require(sorted(os.listdir(sfd)) == sorted(expected),
                            f"sprites inventory differs: {name}")
                    sprites = {}
                    for child in sorted(expected):
                        require(read_regular_coherent(sfd, child, CHAR_MAX_BYTES)[1] == expected[child],
                                f"sprite changed: {name}/{child}")
                        sprites[child] = expected[child]
                    observed[name] = sprites
            else:
                raise CheckFailed(f"invalid expected character entry: {name}")
        return observed


def load_bundled_characters(content_dir=None, scaffold_dir=None):
    scaf = ST_SCAFFOLD_DIR if scaffold_dir is None else scaffold_dir
    try:
        with open_dir_nofollow(scaf) as sfd:
            require("index.json" not in os.listdir(sfd), "unexpected scaffold content index")
    except FileNotFoundError:
        pass

    out = {}
    with open_dir_nofollow(ST_CONTENT_DIR if content_dir is None else content_dir) as cfd:
        entries = json.loads(read_regular_coherent(cfd, "index.json", 1 << 20)[0].decode("utf-8"))
        require(isinstance(entries, list), "bad content index")
        for item in entries:
            if not isinstance(item, dict):
                continue
            kind = item.get("type")
            if kind not in ("character", "sprites"):
                continue
            rel = item.get("filename")
            require(isinstance(rel, str) and bool(rel) and not rel.startswith("/") and "\\" not in rel,
                    "invalid bundled content filename")
            parts = rel.split("/")
            require(all(part not in ("", ".", "..") for part in parts), "unsafe bundled content path")
            base = parts[-1]
            require(base not in W1_SYNTHETIC_AVATARS and base not in out,
                    f"colliding bundled character target: {base}")
            with ExitStack() as stack:
                cur = cfd
                for seg in parts[:-1]:
                    cur = stack.enter_context(descriptor(seg, DIR_FLAGS, parent=cur))
                if kind == "character":
                    out[base] = read_regular_coherent(cur, base, CHAR_MAX_BYTES)[1]
                else:
                    with descriptor(base, DIR_FLAGS, parent=cur) as sfd:
                        children = sorted(os.listdir(sfd))
                        require(1 <= len(children) <= MAX_SPRITE_ENTRIES,
                                f"invalid bundled sprites count: {base}")
                        out[base] = {
                            child: read_regular_coherent(sfd, child, CHAR_MAX_BYTES)[1]
                            for child in children
                        }
    require(any(isinstance(v, str) for v in out.values())
            and any(isinstance(v, dict) for v in out.values()),
            "incomplete bundled characters index")
    return out


def _inv_card(cfd, c):
    try:
        with descriptor(c, DIR_FLAGS, parent=cfd) as dfd:
            return {f: {"size": (s := os.stat(f, dir_fd=dfd, follow_symlinks=False)).st_size,
                        "mode": stat.S_IMODE(s.st_mode)} for f in sorted(os.listdir(dfd))[:16]}
    except OSError as e:
        return f"errno:{e.errno}"


def observe_store_inventory(root, handles):
    out = {}
    for h in handles:
        try:
            with open_dir_nofollow(Path(root) / h) as ufd:
                if "chromaticHub" not in os.listdir(ufd):
                    out[h] = "absent"
                    continue
                with descriptor("chromaticHub", DIR_FLAGS, parent=ufd) as hfd:
                    he = sorted(os.listdir(hfd))[:16]
                    info = {"entries": he}
                    if "cards" in he:
                        with descriptor("cards", DIR_FLAGS, parent=hfd) as cfd:
                            cn = sorted(os.listdir(cfd))
                            info["cards"] = {c: _inv_card(cfd, c) for c in cn[:32]}
                            if len(cn) > 32:
                                info["cardsTruncated"] = len(cn)
                    out[h] = info
        except FileNotFoundError:
            out[h] = "user_absent"
        except (OSError, CheckFailed) as e:
            out[h] = f"error:{getattr(e, 'errno', 'check')}"
    return out


def prepare_w1_root():
    init_home_dirs()
    root, cfg = Path("/work/data/w1"), Path("/work/config/w1.yaml")
    a_dir, avs = root / USER_A / "characters", (W1_AVATAR_SHARED, W1_AVATAR_CLONE, W1_AVATAR_REBIND)
    a_dir.mkdir(parents=True)
    for n in avs:
        (a_dir / n).write_bytes(PNG)
    write_st_config(cfg, multi=True)
    inspect_characters_dir(root / USER_A, dict.fromkeys(avs, PNG_SHA))
    inspect_sidecar_store(root / USER_A, {})
    require(digest(PLUGIN) == W1_ENTRY_SHA, "W1 entrypoint changed")
    return root, cfg


def _parse_plugin_code(parsed):
    if isinstance(parsed, dict):
        code = parsed.get("code")
        if isinstance(code, str) and code in PLUGIN_ERROR_CODES:
            return code
    return None


def _fail_plugin_response(lbl, status, code, reason):
    details = {"step": lbl, "httpStatus": status}
    if code is not None:
        details["pluginCode"] = code
    if code == "WRITE_UNCERTAIN":
        details["uncertainMutation"] = True
    suffix = f"HTTP {status} {code}" if code else f"HTTP {status}"
    raise CheckFailed(f"{lbl} {reason} ({suffix})", **details)


def expect_plugin_ok(lbl, resp, exp=None):
    st, hdr, body = resp
    parsed = None
    json_ok = False
    try:
        parsed = json.loads(body)
        json_ok = True
    except (UnicodeDecodeError, ValueError):
        pass
    code = _parse_plugin_code(parsed)
    if st != 200 or hdr.get_all("Cache-Control") != ["no-store"]:
        _fail_plugin_response(lbl, st, code, "bad status/header")
    if not json_ok:
        _fail_plugin_response(lbl, st, None, "invalid JSON")
    if exp is not None and parsed != exp:
        _fail_plugin_response(lbl, st, code, "unexpected JSON")
    return parsed


def expect_plugin_error(lbl, resp, exp_st, exp_code, *, recoverable):
    st, hdr, body = resp
    parsed = None
    json_ok = False
    try:
        parsed = json.loads(body)
        json_ok = True
    except (UnicodeDecodeError, ValueError):
        pass
    code = _parse_plugin_code(parsed)
    if st != exp_st or hdr.get_all("Cache-Control") != ["no-store"]:
        _fail_plugin_response(lbl, st, code, "bad error status/header")
    det = parsed.get("details") if isinstance(parsed, dict) else None
    rk = {"ok", "code", "message", "recoverable"}
    valid = (
        json_ok and isinstance(parsed, dict) and rk <= set(parsed) <= (rk | {"details"})
        and parsed["ok"] is False and parsed["code"] == exp_code
        and parsed["recoverable"] is recoverable and isinstance(parsed["message"], str)
        and ("details" not in parsed or (isinstance(det, dict) and set(det) == {"reason"}
                                         and isinstance(det["reason"], str)))
    )
    if not valid:
        _fail_plugin_response(lbl, st, code, "bad error envelope")
    return {"status": st, "code": exp_code, "recoverable": recoverable, "noStore": True}


def send_mutator(c, step, path, body, root, *, csrf="valid"):
    try:
        return c.request(path, body, csrf=csrf)
    except (CheckFailed, urllib.error.URLError, OSError) as err:
        r = str(err) if isinstance(err, CheckFailed) else f"transport error ({type(err).__name__})"
        raise CheckFailed(f"uncertain mutation outcome during {step}: {r}", uncertainMutation=True,
                          step=step, storeInventory=observe_store_inventory(root, (USER_A, USER_B))) from None


def parse_new_uuid(val, lbl, seen):
    require(isinstance(val, str) and bool(UUID_V4_RE.fullmatch(val)) and val not in seen, f"bad UUID: {lbl}")
    seen.add(val)
    return val


def login_account(c, handle):
    c.obtain_token()
    res = expect(f"{handle} login", c.request("/api/users/login", {"handle": handle}), 200, {"handle": handle})
    c.obtain_token()
    return res


class W1Harness:
    def __init__(self, root, steps, seen):
        self.root, self.steps, self.seen = root, steps, seen

    def res_b(self, c, k, av, st):
        expect_plugin_ok(k, c.request(API + "resolve", {"avatar": av}), ok_bound(st))
        self.steps[k] = _rev_rec(st, code="BOUND")

    def res_u(self, c, k, av, rec, flag=False):
        expect_plugin_ok(k, c.request(API + "resolve", {"avatar": av}),
                         {"ok": True, "value": {"status": "UNBOUND", "avatar": av, "recoveryAvailable": rec}})
        self.steps[k] = {"status": 200, "code": "UNBOUND", "noStore": True, **({"recoveryAvailable": rec} if flag else {})}

    def create(self, c, k, av):
        d = expect_plugin_ok(k, send_mutator(c, k, API + "create", {"avatar": av}, self.root))
        cid = parse_new_uuid(d.get("value", {}).get("cardId") if isinstance(d, dict) else None, k, self.seen)
        st = make_state(cid, av, 1, 0, [])
        require(d == ok_bound(st, True), f"{k} payload")
        self.steps[k] = _rev_rec(st, changed=True)
        return cid, st

    def add(self, c, k, st, name, desc, aliases):
        prev = st["registry"]["characters"]
        cmd = {"type": "add", "character": {"name": name, "descriptor": desc, "aliases": list(aliases)}}
        d = expect_plugin_ok(k, send_mutator(c, k, API + "mutate", mut_body(
            st["cardId"], st["avatar"], st["storageRevision"], st["registry"]["revision"], cmd), self.root))
        chs = d.get("value", {}).get("registry", {}).get("characters") if isinstance(d, dict) else None
        require(isinstance(chs, list) and len(chs) == len(prev) + 1 and isinstance(chs[-1], dict), f"{k} no char")
        chid = parse_new_uuid(chs[-1].get("id"), k, self.seen)
        ch = make_char(chid, name, desc, aliases)
        nxt = make_state(st["cardId"], st["avatar"], st["storageRevision"] + 1, st["registry"]["revision"] + 1, [*prev, ch])
        require(d == ok_bound(nxt, True), f"{k} payload")
        self.steps[k] = _rev_rec(nxt, changed=True)
        return chid, ch, nxt

    def upd(self, c, k, st, ch, nxt, chg, **kw):
        expect_plugin_ok(k, send_mutator(c, k, API + "mutate", mut_body(
            st["cardId"], st["avatar"], st["storageRevision"], st["registry"]["revision"],
            {"type": "update", "character": ch}), self.root), ok_bound(nxt, chg))
        self.steps[k] = _rev_rec(nxt, changed=chg, **kw)

    def merr(self, c, k, rt, body, st, code, rec=False):
        self.steps[k] = expect_plugin_error(k, send_mutator(c, k, API + rt, body, self.root), st, code, recoverable=rec)

    def add_err(self, c, k, cid, av, sr, rr, nm, st, code, rec=False):
        self.merr(c, k, "mutate", mut_body(cid, av, sr, rr, {"type": "add", "character": {"name": nm}}), st, code, rec)


def _chk_store(u, exp, prev=None, res=None):
    obs = inspect_sidecar_store(u, exp, residue=res)
    require(prev is None or obs == prev, "store changed")
    return obs


def run_w1_lifetime1(root, bundled, ctx):
    steps, seen, ua, ub = {}, set(), root / USER_A, root / USER_B
    sh, cl, rb = W1_AVATAR_SHARED, W1_AVATAR_CLONE, W1_AVATAR_REBIND
    ac, am, bm, h = {sh: PNG_SHA, cl: PNG_SHA, rb: PNG_SHA}, {}, {}, W1Harness(root, steps, seen)
    ca_chk = lambda prev=None, res=None: _chk_store(ua, am, prev, res)
    cb_chk = lambda prev=None: _chk_store(ub, bm, prev)
    anon, ca, cb = Client(), Client(), Client()
    anon.obtain_token()
    steps["loginA"] = login_account(ca, USER_A)
    for k, cli, csrf in (("anonCreate", anon, "valid"), ("missingCsrfCreate", ca, "missing"), ("invalidCsrfCreate", ca, "invalid")):
        steps[k] = expect(k, send_mutator(cli, k, API + "create", {"avatar": sh}, root, csrf=csrf), 403)
    ca_chk()
    inspect_characters_dir(ua, ac)
    h.res_u(ca, "aInitialResolve", sh, False)
    steps["createUserB"] = expect("createUserB", ca.request("/api/users/create", {"handle": USER_B, "name": USER_B_NAME, "admin": False}), 200, {"handle": USER_B})
    steps["loginB"] = login_account(cb, USER_B)
    steps["bNonAdminCreate"] = expect("bNonAdminCreate", cb.request("/api/users/create", {"handle": "g6-w1-denied", "name": "Denied", "admin": False}), 403)
    inspect_characters_dir(ua, ac)
    ca_chk()
    seeded_b = inspect_characters_dir(ub, bundled)
    with open_dir_nofollow(ub) as ubfd, descriptor("characters", DIR_FLAGS, parent=ubfd) as bcfd:
        for n in (sh, rb):
            write_exclusive_file(bcfd, n, PNG, 0o600)
    bc = {**seeded_b, sh: PNG_SHA, rb: PNG_SHA}
    inspect_characters_dir(ub, bc)
    cb_chk()
    h.res_u(cb, "bInitialResolve", sh, False)
    a_cid, am[a_cid] = h.create(ca, "aCreate", sh)
    oa_cr = ca_chk()
    cb_chk()
    inspect_characters_dir(ua, ac)
    h.merr(ca, "aDuplicateCreate", "create", {"avatar": sh}, 409, "ALREADY_BOUND")
    ca_chk(oa_cr)
    a_chid, a_ch, am[a_cid] = h.add(ca, "aMutateAdd", am[a_cid], "Alpha-A", "Synthetic W1 card A", ["A1"])
    oa_add = ca_chk()
    require(oa_add[a_cid]["sha256"] != oa_cr[a_cid]["sha256"], "A mutate unchanged")
    h.upd(ca, "aMutateNoop", am[a_cid], a_ch, am[a_cid], False, inodeUnchanged=True)
    ca_chk(oa_add)
    h.add_err(ca, "aMutateStale", a_cid, sh, 1, 0, "Stale-Denied", 409, "REVISION_CONFLICT", rec=True)
    ca_chk(oa_add)
    b_cid, bm[b_cid] = h.create(cb, "bCreate", sh)
    cb_chk()
    ca_chk(oa_add)
    b_chid, b_ch, bm[b_cid] = h.add(cb, "bMutateAdd", bm[b_cid], "Beta-B", "Synthetic W1 card B", ["B1"])
    ob_add = cb_chk()
    ca_chk(oa_add)
    h.add_err(cb, "bCrossUserMutate", a_cid, sh, 2, 1, "CrossUser-Denied", 409, "STALE_CARD_LOCATOR")
    ca_chk(oa_add)
    cb_chk(ob_add)
    h.res_b(cb, "bResolveOwn", sh, bm[b_cid])
    cd = expect_plugin_ok("aClone", send_mutator(ca, "aClone", API + "clone", {
        "sourceCardId": a_cid, "sourceAvatar": sh, "targetAvatar": cl, "expectedSourceStorageRevision": 2}, root))
    a_clid = parse_new_uuid(cd.get("value", {}).get("cardId") if isinstance(cd, dict) else None, "aCloneId", seen)
    am[a_clid] = make_state(a_clid, cl, 1, 1, [dict(a_ch, aliases=list(a_ch["aliases"]))])
    require(cd == ok_bound(am[a_clid], True), "aClone payload")
    steps["aClone"] = _rev_rec(am[a_clid], changed=True)
    require(ca_chk()[a_cid] == oa_add[a_cid], "source changed on clone")
    cl_ch = make_char(a_chid, "Alpha-Clone", "Independent clone mutation", ["A1", "Clone"])
    nxt_cl = make_state(a_clid, cl, 2, 2, [cl_ch])
    h.upd(ca, "aCloneMutate", am[a_clid], cl_ch, nxt_cl, True, sourceUnchanged=True)
    am[a_clid] = nxt_cl
    oa_clm = ca_chk()
    require(oa_clm[a_cid] == oa_add[a_cid], "source changed on clone mutate")
    rb_req = {"cardId": a_cid, "fromAvatar": sh, "toAvatar": rb, "expectedStorageRevision": 2}
    h.merr(ca, "aRebindDuplicate", "rebind", rb_req, 409, "DUPLICATE_NOT_RENAME")
    ca_chk(oa_clm)
    with open_dir_nofollow(ua) as uafd, descriptor("characters", DIR_FLAGS, parent=uafd) as acfd:
        os.replace(sh, rb, src_dir_fd=acfd, dst_dir_fd=acfd)
    ac = {cl: PNG_SHA, rb: PNG_SHA}
    inspect_characters_dir(ua, ac)
    for c, k, cands in ((ca, "aOrphanCandidates", [{"avatar": sh, "cardId": a_cid, "storageRevision": 2}]), (cb, "bOrphanExclusion", [])):
        expect_plugin_ok(k, c.request(API + "recovery-candidates", {"avatar": rb}), {"ok": True, "value": {"candidates": cands}})
        steps[k] = {"status": 200, "candidateCount": len(cands), "noStore": True}
    h.res_u(ca, "aOrphanResolve", rb, True, flag=True)
    h.res_u(cb, "bUnboundResolve", rb, False, flag=True)
    am[a_cid] = make_state(a_cid, rb, 3, 1, [a_ch])
    expect_plugin_ok("aRebindOrphan", send_mutator(ca, "aRebindOrphan", API + "rebind", rb_req, root), ok_bound(am[a_cid], True))
    steps["aRebindOrphan"] = _rev_rec(am[a_cid], changed=True)
    oa_reb = ca_chk()
    cb_chk(ob_add)
    a_cdir = ua / "chromaticHub" / "cards" / a_cid
    with open_dir_nofollow(a_cdir) as afd:
        res_di = write_exclusive_file(afd, W1_RESIDUE_NAME, W1_RESIDUE_BYTES, 0o600)
    rspec = (a_cid, W1_RESIDUE_NAME, W1_RESIDUE_BYTES)
    ca_chk(oa_reb, rspec)
    steps["aResidueResolveOther"] = expect_plugin_error("aResidueResolveOther", ca.request(API + "resolve", {"avatar": cl}), 503, "STORAGE_UNAVAILABLE", recoverable=False)
    h.add_err(ca, "aResidueMutateOther", a_clid, cl, 2, 2, "Blocked-By-Residue", 503, "STORAGE_UNAVAILABLE")
    ca_chk(oa_reb, rspec)
    h.res_b(cb, "bDuringResidueResolve", sh, bm[b_cid])
    b_ch = make_char(b_chid, "Beta-B-Live", "B usable during A residue", ["B1", "Live"])
    nxt_b = make_state(b_cid, sh, 3, 2, [b_ch])
    h.upd(cb, "bDuringResidueMutate", bm[b_cid], b_ch, nxt_b, True)
    bm[b_cid] = nxt_b
    ob_res = cb_chk()
    ca_chk(oa_reb, rspec)
    with open_dir_nofollow(a_cdir) as afd:
        r_raw, _, cur_di, _ = read_regular_coherent(afd, W1_RESIDUE_NAME, 4096, expected_mode=0o600)
        require(cur_di == res_di and r_raw == W1_RESIDUE_BYTES, "residue identity changed")
        os.unlink(W1_RESIDUE_NAME, dir_fd=afd)
    ca_chk(oa_reb)
    h.res_b(ca, "aAfterResidueResolveMain", rb, am[a_cid])
    h.res_b(ca, "aAfterResidueResolveClone", cl, am[a_clid])
    ctx.update({"aMap": am, "bMap": bm, "aChars": ac, "bChars": bc, "seededB": seeded_b, "seenIds": seen,
                "steps1": steps, "obsA1": oa_reb, "obsB1": ob_res,
                "ids1": {"aCardId": a_cid, "aCharId": a_chid, "aCloneId": a_clid, "bCardId": b_cid, "bCharId": b_chid}})


def verify_w1_oracle_snapshot(root, ctx):
    ua, ub, ids = root / USER_A, root / USER_B, ctx["ids1"]
    oa, ob = inspect_sidecar_store(ua, ctx["aMap"]), inspect_sidecar_store(ub, ctx["bMap"])
    require(digest(PLUGIN) == W1_ENTRY_SHA, "W1 entrypoint changed")
    return {"aStateSha256": oa[ids["aCardId"]]["sha256"], "aCloneStateSha256": oa[ids["aCloneId"]]["sha256"],
            "bStateSha256": ob[ids["bCardId"]]["sha256"], "aCharacters": inspect_characters_dir(ua, ctx["aChars"]),
            "bCharacters": inspect_characters_dir(ub, ctx["bChars"]), "residueCleared": True}, oa, ob


def run_w1_lifetime2(root, ctx):
    steps, ids, am, bm = {}, ctx["ids1"], ctx["aMap"], ctx["bMap"]
    a_cid, a_clid, b_cid = ids["aCardId"], ids["aCloneId"], ids["bCardId"]
    ua, ub, sh, cl, rb = root / USER_A, root / USER_B, W1_AVATAR_SHARED, W1_AVATAR_CLONE, W1_AVATAR_REBIND
    h, ca, cb = W1Harness(root, steps, ctx["seenIds"]), Client(), Client()
    steps["loginA"], steps["loginB"] = login_account(ca, USER_A), login_account(cb, USER_B)
    h.res_b(ca, "aRestartResolveMain", rb, am[a_cid])
    h.res_b(ca, "aRestartResolveClone", cl, am[a_clid])
    h.res_b(cb, "bRestartResolveMain", sh, bm[b_cid])
    h.res_u(cb, "bRestartResolveUnbound", rb, False, flag=True)
    a_ch2_id, _, am[a_cid] = h.add(ca, "aPostRestartMutate", am[a_cid], "Alpha-PostRestart", "Added in lifetime 2", ["L2"])
    oa_l2 = _chk_store(ua, am)
    require(oa_l2[a_cid]["sha256"] != ctx["obsA1"][a_cid]["sha256"] and oa_l2[a_clid] == ctx["obsA1"][a_clid], "post-restart oracle")
    _chk_store(ub, bm, ctx["obsB1"])
    h.add_err(ca, "aPostRestartStale", a_cid, rb, 3, 1, "PostRestart-Stale", 409, "REVISION_CONFLICT", rec=True)
    _chk_store(ua, am, oa_l2)
    ctx["ids2"], ctx["steps2"] = {**ids, "aChar2Id": a_ch2_id}, steps


def run_w1_server_phase(root, cfg, details, fn):
    with server(root, cfg, enabled=True, failure_details=details):
        try:
            fn()
        except BaseException as err:
            if not (isinstance(err, CheckFailed) and "storeInventory" in err.details):
                inv = observe_store_inventory(root, (USER_A, USER_B))
                details["storeInventory"] = inv
                if isinstance(err, CheckFailed):
                    err.details["storeInventory"] = inv
            raise


def run_w1(state):
    state["phase"] = "fixture"
    root, cfg = prepare_w1_root()
    bundled, ctx, sd = load_bundled_characters(), {}, "SIGTERM, exit 0, port released"
    for num, fn in ((1, lambda: run_w1_lifetime1(root, bundled, ctx)), (2, lambda: run_w1_lifetime2(root, ctx))):
        state["phase"], state["details"] = f"w1-lifetime-{num}", {}
        run_w1_server_phase(root, cfg, state["details"], fn)
        snap, oa, ob = verify_w1_oracle_snapshot(root, ctx)
        if num == 1:
            require(oa == ctx["obsA1"] and ob == ctx["obsB1"], "store changed on stop")
            emit("w1_lifetime", lifetime=1, entrySha256=W1_ENTRY_SHA, ids=ctx["ids1"], steps=ctx["steps1"],
                 seededBCharacters=ctx["seededB"], oracle=snap, shutdown=sd)
            state["phase"], state["details"] = "w1-stopped", {}
            o_stop, oas, obs = verify_w1_oracle_snapshot(root, ctx)
            require(o_stop == snap and oas == ctx["obsA1"] and obs == ctx["obsB1"], "stopped oracle mismatch")
            emit("w1_stopped", entrySha256=W1_ENTRY_SHA, ids=ctx["ids1"], oracle=o_stop)
            o1 = snap
        else:
            require(snap["aStateSha256"] != o1["aStateSha256"] and snap["aCloneStateSha256"] == o1["aCloneStateSha256"]
                    and snap["bStateSha256"] == o1["bStateSha256"], "post-restart digest mismatch")
            emit("w1_lifetime", lifetime=2, entrySha256=W1_ENTRY_SHA, ids=ctx["ids2"], steps=ctx["steps2"], oracle=snap, shutdown=sd)
    emit("complete", mode="w1", entrySha256=W1_ENTRY_SHA)


def stop_requested(_signal, _frame):
    raise CheckFailed("supervisor interrupted")


def main(probe):
    state = {"phase": "boundary", "details": {}}
    try:
        mode = probe.get("mode", "read-only")
        entry_sha_for(mode)
        check_boundary(probe)
        state["phase"] = "runtime"
        verify_node(probe["nodeSha256"])
        if mode == "w1":
            run_w1(state)
            return 0
        state["phase"] = "fixture"
        roots = prepare_roots()
        for case, root in (("disabled", "single"), ("enabled", "single"), ("multi-user", "multi")):
            state["phase"], state["details"] = case, {}
            run_case(case, *roots[root], failure_details=state["details"])
        require(digest(PLUGIN) == ENTRY_SHA, "shipping entrypoint changed")
        emit("complete", entrySha256=ENTRY_SHA)
        return 0
    except CheckFailed as error:
        failure = str(error)
        state["details"] = error.details or state["details"]
    except OSError as error:
        failure = f"system operation failed (errno={error.errno})"
    except (ValueError, TypeError, KeyError, subprocess.SubprocessError):
        failure = "invalid or incomplete setup, HTTP or lifecycle evidence"
    emit("failure", phase=state["phase"], reason=failure, **state["details"])
    return 1


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, stop_requested)
    signal.signal(signal.SIGINT, stop_requested)
    sys.exit(main(json.loads(sys.argv[1])))
