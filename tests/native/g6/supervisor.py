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


class CheckFailed(Exception):
    """Fixed diagnostic with no request or workload log data."""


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


class ServerLog:
    """Drain continuously and retain only byte counts and safe failure classifications."""

    def __init__(self, pipe):
        self.pipe = pipe
        self.length = 0
        self.failure = None
        self.reader = threading.Thread(target=self.read, daemon=True)
        self.reader.start()

    def read(self):
        markers = (b"erofs", b"read-only file system", b"eacces", b"enospc",
                   b"plugin loading failed", b"a critical error has occurred", b"uncaught exception")
        tail = b""
        try:
            while block := os.read(self.pipe.fileno(), 8192):
                self.length += len(block)
                contents = tail + block.lower()
                tail = contents[-64:]
                if self.length > LOG_LIMIT:
                    self.failure = "SillyTavern log limit exceeded"
                elif any(marker in contents for marker in markers):
                    self.failure = "SillyTavern reported a startup, plugin or filesystem error"
        except OSError:
            self.failure = "SillyTavern log pipe failed"

    def check(self):
        require(self.failure is None, self.failure)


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
        require(proc.poll() is None, "SillyTavern exited before readiness")
        bound = listeners()
        if bound:
            require(bound == expected, "unexpected SillyTavern listening address")
            return
        time.sleep(0.1)
    raise CheckFailed("SillyTavern startup timed out")


def terminate_server(proc):
    if proc.poll() is not None:
        return False
    proc.terminate()
    try:
        return proc.wait(timeout=STOP_SECONDS) == 0
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
        proc.wait(timeout=5)
        return False


@contextmanager
def server(root, config, enabled):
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
    primary_failure = False
    try:
        wait_ready(proc, log)
        yield
    except BaseException:
        primary_failure = True
        raise
    finally:
        try:
            graceful = terminate_server(proc)
            log.reader.join(timeout=5)
            require(not log.reader.is_alive(), "SillyTavern log did not close")
            log.check()
            require(graceful, "SillyTavern did not exit gracefully after SIGTERM")
            port_released()
            process_scope()
        except (CheckFailed, OSError, subprocess.TimeoutExpired):
            if not primary_failure:
                raise
            emit("failure", phase="shutdown", reason="SillyTavern cleanup check failed")
        finally:
            proc.stdout.close()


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


def run_case(case, root, config):
    check_integrity(root)
    with server(root, config, enabled=case != "disabled"):
        observed = check_http(case, Client())
    emit("case", name=case, http=observed, integrity=check_integrity(root),
         shutdown="SIGTERM, exit 0, port released")


def stop_requested(_signal, _frame):
    raise CheckFailed("supervisor interrupted")


def main(probe):
    phase = "boundary"
    try:
        check_boundary(probe)
        phase = "runtime"
        verify_node(probe["nodeSha256"])
        phase = "fixture"
        roots = prepare_roots()
        for phase, root in (("disabled", "single"), ("enabled", "single"), ("multi-user", "multi")):
            run_case(phase, *roots[root])
        require(digest(PLUGIN) == ENTRY_SHA, "shipping entrypoint changed")
        emit("complete", entrySha256=ENTRY_SHA)
        return 0
    except CheckFailed as error:
        failure = str(error)
    except OSError as error:
        failure = f"system operation failed (errno={error.errno})"
    except (ValueError, TypeError, KeyError, subprocess.SubprocessError):
        failure = "invalid or incomplete setup, HTTP or lifecycle evidence"
    emit("failure", phase=phase, reason=failure)
    return 1


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, stop_requested)
    signal.signal(signal.SIGINT, stop_requested)
    sys.exit(main(json.loads(sys.argv[1])))
