"""Host entry point for the reviewed G6 Bubblewrap qualification profiles."""

import argparse
from collections import deque
from contextlib import ExitStack, contextmanager
import errno
import hashlib
import json
import os
from pathlib import Path
import re
import selectors
import signal
import stat
import subprocess
import sys
import time

BWRAP = "/usr/bin/bwrap"
NODE = "/usr/bin/node"
PYTHON = "/usr/bin/python3"
BWRAP_VERSION = "bubblewrap 0.13.1"
PYTHON_VERSION = (3, 14, 10)
ST_COMMIT = "06bde939fb1e9c4c8d8641d810f0a916b5bce127"
ST_TREE = "9218207b1e3bfe78224afe10e71ece3b8e79f572"
LOCK_SHA = "5ee4095a82d2b326e30290480b33529553cba60d2f418bc086ed3c08d874d888"
SERVER_SHA = "cf0bf95e2172de47dccbc194d7aaefa7546774ad86cc4a49dcecdb97c4d3f58a"
NPMRC_SHA = "64bd533f3082eb3251f284084937c6e1093d3f69a67111be5ed0e627413bfaba"
PLUGIN_SHA = "605c596fa191a382d8ae4e59608319183bd115df3c2536942830d054d6e7c908"
PLUGIN_FILES_SHA = "492caa5cfdd18e0df9a41bed7419ee4d2cf215dfa09fe3cd28652a878aa109df"
W1_PLUGIN_SHA = "7adab10b579c01c3b3bfe91c30b8b61ad7e0a16fb6369e3e274cbbc19ee62c66"
W1_PLUGIN_FILES_SHA = "535ed99bc90f2d4115b62849198e7f6fdc47d4d9ef079167ff9146d447482fc2"
PNG_SHA = "431ced6916a2a21a156e38701afe55bbd7f88969fbbfc56d7fe099d47f265460"
UUID_V4_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
W1_AVATAR_SHARED = "G6_W1_Shared.png"
W1_AVATAR_CLONE = "G6_W1_Clone.png"
W1_AVATAR_REBIND = "G6_W1_Rebind.png"
W1_SYNTHETIC_AVATARS = frozenset((W1_AVATAR_SHARED, W1_AVATAR_CLONE, W1_AVATAR_REBIND))
UID = 1000
NAMESPACES = ("user", "pid", "ipc", "uts", "net", "mnt")
ALIASES = {"bin": "usr/bin", "lib": "usr/lib", "lib64": "usr/lib"}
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
DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
FILE_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
MANIFEST_LIMIT = 64 * 1024 * 1024
SUPERVISOR_SOURCE_LIMIT = 128 * 1024
STREAM_LIMIT = 64 * 1024
CASES = ["disabled", "enabled", "multi-user"]
HTTP_STATUS = [
    {"resolve": {"status": 503, "code": "HTTP_DISABLED"}},
    {
        "resolve": {"status": 200, "code": "UNBOUND", "noStore": True},
        "recovery-candidates": {"status": 200, "candidateCount": 0, "noStore": True},
        **dict.fromkeys(("create", "mutate", "rebind", "clone"), {"status": 403, "code": "WRITES_DISABLED"}),
        "missing-csrf": {"status": 403},
        "invalid-csrf": {"status": 403},
    },
    {"anonymous": {"status": 403}, "login": {"status": 200},
     "resolve": {"status": 200, "code": "UNBOUND", "noStore": True}},
]
W1_LIFE1_STEPS = {
    "anonCreate": {"status": 403},
    "loginA": {"status": 200},
    "missingCsrfCreate": {"status": 403},
    "invalidCsrfCreate": {"status": 403},
    "aInitialResolve": {"status": 200, "code": "UNBOUND", "noStore": True},
    "createUserB": {"status": 200},
    "loginB": {"status": 200},
    "bNonAdminCreate": {"status": 403},
    "bInitialResolve": {"status": 200, "code": "UNBOUND", "noStore": True},
    "aCreate": {"status": 200, "changed": True, "storageRevision": 1, "registryRevision": 0, "noStore": True},
    "aDuplicateCreate": {"status": 409, "code": "ALREADY_BOUND", "recoverable": False, "noStore": True},
    "aMutateAdd": {"status": 200, "changed": True, "storageRevision": 2, "registryRevision": 1, "noStore": True},
    "aMutateNoop": {
        "status": 200, "changed": False, "storageRevision": 2, "registryRevision": 1,
        "noStore": True, "inodeUnchanged": True,
    },
    "aMutateStale": {"status": 409, "code": "REVISION_CONFLICT", "recoverable": True, "noStore": True},
    "bCreate": {"status": 200, "changed": True, "storageRevision": 1, "registryRevision": 0, "noStore": True},
    "bMutateAdd": {"status": 200, "changed": True, "storageRevision": 2, "registryRevision": 1, "noStore": True},
    "bCrossUserMutate": {"status": 409, "code": "STALE_CARD_LOCATOR", "recoverable": False, "noStore": True},
    "bResolveOwn": {"status": 200, "code": "BOUND", "storageRevision": 2, "registryRevision": 1, "noStore": True},
    "aClone": {"status": 200, "changed": True, "storageRevision": 1, "registryRevision": 1, "noStore": True},
    "aCloneMutate": {
        "status": 200, "changed": True, "storageRevision": 2, "registryRevision": 2,
        "noStore": True, "sourceUnchanged": True,
    },
    "aRebindDuplicate": {"status": 409, "code": "DUPLICATE_NOT_RENAME", "recoverable": False, "noStore": True},
    "aOrphanCandidates": {"status": 200, "candidateCount": 1, "noStore": True},
    "aOrphanResolve": {"status": 200, "code": "UNBOUND", "recoveryAvailable": True, "noStore": True},
    "bOrphanExclusion": {"status": 200, "candidateCount": 0, "noStore": True},
    "bUnboundResolve": {"status": 200, "code": "UNBOUND", "recoveryAvailable": False, "noStore": True},
    "aRebindOrphan": {"status": 200, "changed": True, "storageRevision": 3, "registryRevision": 1, "noStore": True},
    "aResidueResolveOther": {"status": 503, "code": "STORAGE_UNAVAILABLE", "recoverable": False, "noStore": True},
    "aResidueMutateOther": {"status": 503, "code": "STORAGE_UNAVAILABLE", "recoverable": False, "noStore": True},
    "bDuringResidueResolve": {"status": 200, "code": "BOUND", "storageRevision": 2, "registryRevision": 1, "noStore": True},
    "bDuringResidueMutate": {"status": 200, "changed": True, "storageRevision": 3, "registryRevision": 2, "noStore": True},
    "aAfterResidueResolveMain": {"status": 200, "code": "BOUND", "storageRevision": 3, "registryRevision": 1, "noStore": True},
    "aAfterResidueResolveClone": {"status": 200, "code": "BOUND", "storageRevision": 2, "registryRevision": 2, "noStore": True},
}
W1_LIFE2_STEPS = {
    "loginA": {"status": 200},
    "loginB": {"status": 200},
    "aRestartResolveMain": {"status": 200, "code": "BOUND", "storageRevision": 3, "registryRevision": 1, "noStore": True},
    "aRestartResolveClone": {"status": 200, "code": "BOUND", "storageRevision": 2, "registryRevision": 2, "noStore": True},
    "bRestartResolveMain": {"status": 200, "code": "BOUND", "storageRevision": 3, "registryRevision": 2, "noStore": True},
    "bRestartResolveUnbound": {"status": 200, "code": "UNBOUND", "recoveryAvailable": False, "noStore": True},
    "aPostRestartMutate": {"status": 200, "changed": True, "storageRevision": 4, "registryRevision": 2, "noStore": True},
    "aPostRestartStale": {"status": 409, "code": "REVISION_CONFLICT", "recoverable": True, "noStore": True},
}


class Refusal(Exception):
    """A fixed diagnostic that is safe to include in evidence."""


def require(condition, message):
    if not condition:
        raise Refusal(message)


def encode(value):
    return json.dumps(value, separators=(",", ":"), sort_keys=True).encode("ascii")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def file_sha(path):
    with open(path, "rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


@contextmanager
def descriptor(path, flags, *, parent=None):
    fd = os.open(path, flags, dir_fd=parent)
    try:
        yield fd
    finally:
        os.close(fd)


@contextmanager
def open_directory(path):
    """Open each absolute component without following symlinks."""
    parts = path.split("/")
    require(parts[0] == "" and all(p not in ("", ".", "..") for p in parts[1:]),
            "expected a canonical absolute directory")
    with ExitStack() as stack:
        fd = stack.enter_context(descriptor("/", DIR_FLAGS))
        for part in parts[1:]:
            fd = stack.enter_context(descriptor(part, DIR_FLAGS, parent=fd))
        yield fd


def identity(fd):
    info = os.fstat(fd)
    return [info.st_dev, info.st_ino]


def host_mountpoints():
    # mountinfo escapes whitespace and backslashes in path fields.
    return [
        re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), line.split()[4])
        for line in Path("/proc/self/mountinfo").read_text().splitlines()
    ]


def no_nested_mounts(root, mountpoints):
    require(not any(path.startswith(root + "/") for path in mountpoints),
            "unexpected nested mount in a read-only input")


def check_stage_mounts(stage):
    mounts = host_mountpoints()
    require(stage not in mounts and stage.rsplit("/", 1)[0] not in mounts,
            "stage or run directory is a mount point")
    no_nested_mounts(stage, mounts)


def stage_parent(stage):
    home = os.environ.get("HOME", "")
    require(home.startswith("/") and not home.endswith("/"), "expected an absolute HOME")
    prefix = home + "/.local/state/chromatic-hub/g6-inputs/"
    require(stage.startswith(prefix) and stage.endswith("/st"), "stage is outside the dedicated inputs")
    name = stage[len(prefix):-3]
    require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", name), "invalid stage run ID")
    return stage[:-3]


def require_open_path(fd, path):
    require(os.readlink(f"/proc/self/fd/{fd}") == path, "opened directory has a different path")


def regular_file(fd):
    info = os.fstat(fd)
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "expected a single-link regular file")
    return info


def fingerprint(info):
    # Reads may update access time.
    return info.st_dev, info.st_ino, info.st_mode, info.st_nlink, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def read_regular(dir_fd, name, limit):
    with os.fdopen(os.open(name, FILE_FLAGS, dir_fd=dir_fd), "rb") as source:
        regular_file(source.fileno())
        contents = source.read(limit + 1)
    require(len(contents) <= limit, "setup file exceeds its size limit")
    return contents


def verify_link(path, target, entries):
    require(target and not target.startswith("/"), "absolute or empty staged symlink")
    resolved = path.split("/")[:-1]
    pending = deque(target.split("/"))
    hops = 1
    while pending:
        part = pending.popleft()
        if part in ("", "."):
            continue
        if part == "..":
            require(resolved, "staged symlink escapes its root")
            resolved.pop()
            continue
        item = entries.get("/".join([*resolved, part]))
        require(item is not None, "dangling staged symlink")
        if item[0] == "link":
            hops += 1
            require(hops <= 40 and not item[1].startswith("/"), "invalid staged symlink chain")
            pending.extendleft(reversed(item[1].split("/")))
            continue
        require(not pending or item[0] == "dir", "staged symlink traverses a non-directory")
        resolved.append(part)


def scan_stage(root_fd):
    """Inventory the opened object and validate links without following them."""
    entries = {}
    device = os.fstat(root_fd).st_dev

    def visit(fd, prefix):
        for name in sorted(os.listdir(fd)):
            relative = prefix + name
            require(name != ".git", "Git metadata in staged input")
            info = os.stat(name, dir_fd=fd, follow_symlinks=False)
            require(info.st_dev == device, "different filesystem inside staged source")
            mode = stat.S_IMODE(info.st_mode)
            if stat.S_ISDIR(info.st_mode):
                with descriptor(name, DIR_FLAGS, parent=fd) as child_fd:
                    require(fingerprint(os.fstat(child_fd)) == fingerprint(info),
                            "staged directory changed during scan")
                    entries[relative] = ["dir", mode]
                    visit(child_fd, relative + "/")
            elif stat.S_ISREG(info.st_mode):
                with os.fdopen(os.open(name, FILE_FLAGS, dir_fd=fd), "rb") as source:
                    expected = fingerprint(info)
                    require(fingerprint(regular_file(source.fileno())) == expected,
                            "staged file changed during scan")
                    digest = hashlib.file_digest(source, "sha256").hexdigest()
                    require(fingerprint(os.fstat(source.fileno())) == expected, "staged file changed during scan")
                    entries[relative] = ["file", mode, digest]
            elif stat.S_ISLNK(info.st_mode):
                entries[relative] = ["link", os.readlink(name, dir_fd=fd)]
            else:
                raise Refusal("special node in staged source")

    visit(root_fd, "")
    for path, item in entries.items():
        if item[0] == "link":
            verify_link(path, item[1], entries)
    return entries


def mode_pins(mode):
    if mode == "read-only":
        return PLUGIN_SHA, PLUGIN_FILES_SHA
    if mode == "w1":
        return W1_PLUGIN_SHA, W1_PLUGIN_FILES_SHA
    raise Refusal("unknown qualification mode")


def verify_stage_shape(entries, mode="read-only"):
    entry_sha, product_sha = mode_pins(mode)
    for name, digest in (("server.js", SERVER_SHA), ("package-lock.json", LOCK_SHA), (".npmrc", NPMRC_SHA),
                         ("plugins/chromatic-hub/index.mjs", entry_sha)):
        item = entries.get(name)
        require(item is not None and item[0] == "file" and item[2] == digest,
                f"pinned staged {name} differs")

    require(entries.get("node_modules", [None])[0] == "dir", "missing installed dependencies")
    require(not any(name in entries for name in ("config.yaml", ".env", "access.log", "public/characters")),
            "local configuration or logs in staged input")
    require({name for name in entries if name == "data" or name.startswith("data/")}
            == {"data", "data/.gitkeep"} and entries["data"][0] == "dir"
            and entries["data/.gitkeep"][0] == "file",
            "unexpected staged data directory content")

    prefix = "plugins/chromatic-hub/"
    product = []
    for name, item in sorted(entries.items()):
        if not name.startswith("plugins/"):
            continue
        if name in ("plugins/.gitkeep", "plugins/package.json"):
            require(item[0] == "file", "unexpected upstream plugin directory metadata")
        elif name in ("plugins/chromatic-hub", prefix + "src"):
            require(item[0] == "dir", "ChromaticHub directory is missing")
        else:
            require(name.startswith(prefix) and item[0] == "file", "unexpected staged plugin")
            product.append([name[len(prefix):], item[2]])
    require(sha(encode(product)) == product_sha, "staged plugin files differ from the accepted product")


def stage_manifest(fd, stage, mode="read-only"):
    require_open_path(fd, stage)
    check_stage_mounts(stage)
    root = os.fstat(fd)
    entries = scan_stage(fd)
    verify_stage_shape(entries, mode)
    require(fingerprint(os.fstat(fd)) == fingerprint(root), "staged root changed during scan")
    require_open_path(fd, stage)
    check_stage_mounts(stage)
    manifest = encode({"rootMode": stat.S_IMODE(root.st_mode), "entries": entries}) + b"\n"
    require(len(manifest) <= MANIFEST_LIMIT, "generated manifest exceeds its size limit")
    return manifest


def check_usr():
    no_nested_mounts("/usr", host_mountpoints())
    for alias, target in ALIASES.items():
        require(os.path.realpath("/" + alias) == "/" + target and Path("/" + target).is_dir(),
                f"expected Arch /{alias} alias")
    # Read-only binds still expose connectable filesystem sockets.
    def fail(error):
        raise error

    for root, _, files in os.walk("/usr", onerror=fail, followlinks=False):
        for name in files:
            require(not stat.S_ISSOCK(os.lstat(os.path.join(root, name)).st_mode),
                    "filesystem socket in trusted /usr input")
    info = os.stat("/usr", follow_symlinks=False)
    require(stat.S_ISDIR(info.st_mode), "/usr must be a directory")
    no_nested_mounts("/usr", host_mountpoints())
    return [info.st_dev, info.st_ino]


def build_argv(stage_fd, script_fd, sync_fd, probe):
    args = [
        BWRAP, "--unshare-user", "--unshare-pid", "--unshare-ipc", "--unshare-uts", "--unshare-net",
        "--uid", str(UID), "--gid", str(UID), "--disable-userns", "--assert-userns-disabled",
        "--cap-drop", "ALL", "--new-session", "--die-with-parent", "--hostname", "chromatic-g6",
        "--clearenv", "--sync-fd", str(sync_fd),
        "--ro-bind", "/usr", "/usr",
        "--ro-bind-fd", str(stage_fd), "/st",
        "--ro-bind-data", str(script_fd), "/supervisor.py",
        "--perms", "1777", "--size", str(2 * 1024**3), "--tmpfs", "/work",
        "--perms", "1777", "--size", str(512 * 1024**2), "--tmpfs", "/tmp",
        "--proc", "/proc", "--dev", "/dev",
    ]
    for alias, target in ALIASES.items():
        args.extend(("--symlink", target, "/" + alias))
    for key, value in ENV.items():
        args.extend(("--setenv", key, value))
    return [*args, "--remount-ro", "/", "--chdir", "/work", "--",
            PYTHON, "-I", "-B", "/supervisor.py", encode(probe).decode("ascii")]


def verify_features(help_text, argv):
    end = argv.index("--")
    requested = {arg for arg in argv[1:end] if arg.startswith("--")}
    missing = requested - set(re.findall(r"^\s+(--[a-z0-9-]+)\b", help_text, re.MULTILINE))
    require(not missing, "Bubblewrap lacks fixed profile flags: " + ", ".join(sorted(missing)))


def verify_runtime(args, argv):
    require(os.getuid() == os.geteuid() != 0 and os.getgid() == os.getegid(),
            "the launcher needs a non-root host user")
    require(sys.version_info[:3] == PYTHON_VERSION and os.path.samefile(sys.executable, PYTHON),
            "host Python version or executable differs")
    pins = {BWRAP: args.bwrap_sha256, PYTHON: args.python_sha256, NODE: args.node_sha256}
    for path, expected in pins.items():
        require(Path(path).resolve().is_relative_to("/usr") and file_sha(path) == expected,
                f"runtime hash differs for {path}")

    def bwrap_info(flag):
        result = subprocess.run([BWRAP, flag], stdin=subprocess.DEVNULL, capture_output=True,
                                cwd="/", env={}, timeout=10, check=False)
        require(result.returncode == 0 and not result.stderr and len(result.stdout) <= STREAM_LIMIT,
                "Bubblewrap identity or help query failed")
        return result.stdout.decode("ascii")

    require(bwrap_info("--version").strip() == BWRAP_VERSION, "Bubblewrap version differs")
    verify_features(bwrap_info("--help"), argv)
    return {"bwrap": BWRAP_VERSION, "python": ".".join(map(str, PYTHON_VERSION)), "sha256": pins}


def collect(proc, sync_read, timeout):
    """Drain both streams and require EOF on the Bubblewrap reaper's lifetime pipe."""
    buffers = {"stdout": bytearray(), "stderr": bytearray()}
    failure = None
    deadline = time.monotonic() + timeout
    with selectors.DefaultSelector() as selector:
        for file, name in ((proc.stdout, "stdout"), (proc.stderr, "stderr"), (sync_read, "lifetime")):
            selector.register(file, selectors.EVENT_READ, name)

        def drain_until(end, *, stop_on_error):
            nonlocal failure
            while selector.get_map():
                remaining = end - time.monotonic()
                if remaining <= 0:
                    return False
                for key, _ in selector.select(remaining):
                    block = os.read(key.fd, 8192)
                    if not block:
                        selector.unregister(key.fileobj)
                    elif key.data == "lifetime":
                        failure = failure or "unexpected lifetime pipe data"
                    else:
                        buf = buffers[key.data]
                        room = STREAM_LIMIT - len(buf)
                        buf.extend(block[:room])
                        if len(block) > room:
                            failure = failure or "sandbox output truncated"
                if stop_on_error and failure is not None:
                    return False
            return True

        try:
            if not drain_until(deadline, stop_on_error=True):
                failure = failure or "sandbox timed out"
            else:
                proc.wait(timeout=max(0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            failure = failure or "sandbox timed out"
        except (KeyboardInterrupt, InterruptedError):
            failure = failure or "launcher interrupted"
        finally:
            if proc.returncode is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)
            lifetime_closed = drain_until(time.monotonic() + 5, stop_on_error=False)

    if not lifetime_closed:
        failure = failure or "sandbox teardown did not close its pipes"
    return buffers, failure, lifetime_closed


def _valid_boundary_and_node(boundary, node, probe, entry_sha, expected_mode):
    inside = boundary.get("namespaces")
    mounts = boundary.get("mounts")
    return (
        boundary.get("mode") == expected_mode
        and isinstance(inside, dict) and set(inside) == set(NAMESPACES)
        and all(isinstance(inside[name], str)
                and re.fullmatch(re.escape(name) + r":\[\d+\]", inside[name])
                and inside[name] != probe["namespaces"][name] for name in NAMESPACES)
        and boundary.get("stage") == probe["stage"]
        and boundary.get("usr") == probe["usr"]
        and boundary.get("lockSha256") == LOCK_SHA
        and boundary.get("entrySha256") == entry_sha
        and boundary.get("supervisorSha256") == probe["supervisorSha256"]
        and boundary.get("canaryInaccessible") is True and boundary.get("loopback") is True
        and boundary.get("sourceCreateErrno") == errno.EROFS
        and isinstance(mounts, dict) and {"/", "/usr", "/st", "/work", "/tmp", "/proc", "/dev",
                                          "/dev/pts", "/supervisor.py"} <= mounts.keys()
        and node.get("version") == "v24.22.3" and node.get("sha256") == probe["nodeSha256"]
    )


def _valid_uuid_map(ids, required_keys):
    return (
        isinstance(ids, dict)
        and set(ids) == set(required_keys)
        and all(isinstance(ids[k], str) and bool(UUID_V4_RE.fullmatch(ids[k])) for k in required_keys)
        and len(set(ids.values())) == len(required_keys)
    )


def _valid_basename(name):
    return (
        isinstance(name, str) and bool(name)
        and "/" not in name and "\\" not in name
        and name not in (".", "..")
    )


def _valid_seeded_b(seeded):
    if not isinstance(seeded, dict) or not seeded:
        return False
    has_character = False
    has_sprites = False
    for name, val in seeded.items():
        if not (_valid_basename(name) and name not in W1_SYNTHETIC_AVATARS):
            return False
        if isinstance(val, str):
            if not SHA256_RE.fullmatch(val):
                return False
            has_character = True
        elif isinstance(val, dict):
            if not val:
                return False
            if not all(_valid_basename(child) and isinstance(digest, str) and bool(SHA256_RE.fullmatch(digest))
                       for child, digest in val.items()):
                return False
            has_sprites = True
        else:
            return False
    return has_character and has_sprites


def expected_w1_seeded(stage_fd, entries):
    """Derive exact W1 bundled characters-root expectations from the verified stage and manifest."""
    require("default/scaffold/index.json" not in entries, "unexpected scaffold content index in stage")
    idx_entry = entries.get("default/content/index.json")
    require(isinstance(idx_entry, list) and len(idx_entry) == 3 and idx_entry[0] == "file",
            "missing bundled content index in stage")
    with descriptor("default", DIR_FLAGS, parent=stage_fd) as def_fd, \
         descriptor("content", DIR_FLAGS, parent=def_fd) as con_fd:
        raw = read_regular(con_fd, "index.json", 1 << 20)
    require(sha(raw) == idx_entry[2], "bundled content index changed from verified manifest")
    try:
        index = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise Refusal("invalid bundled content index JSON") from None
    require(isinstance(index, list), "bundled content index must be a list")

    expected = {}
    for item in index:
        if not isinstance(item, dict):
            continue
        kind = item.get("type")
        if kind not in ("character", "sprites"):
            continue
        rel_name = item.get("filename")
        require(isinstance(rel_name, str) and bool(rel_name)
                and not rel_name.startswith("/") and "\\" not in rel_name,
                "invalid bundled content filename")
        parts = rel_name.split("/")
        require(all(part not in ("", ".", "..") for part in parts), "unsafe bundled content path")
        base = parts[-1]
        require(_valid_basename(base) and base not in W1_SYNTHETIC_AVATARS and base not in expected,
                "colliding or invalid bundled character target")
        stage_rel = "default/content/" + rel_name
        entry = entries.get(stage_rel)
        if kind == "character":
            require(isinstance(entry, list) and len(entry) == 3 and entry[0] == "file"
                    and isinstance(entry[2], str) and bool(SHA256_RE.fullmatch(entry[2])),
                    "missing or invalid bundled character in stage manifest")
            expected[base] = entry[2]
        else:
            require(isinstance(entry, list) and len(entry) == 2 and entry[0] == "dir",
                    "missing or invalid bundled sprites directory in stage manifest")
            prefix = stage_rel + "/"
            sprites = {}
            for key in sorted(entries):
                if not key.startswith(prefix):
                    continue
                child = key[len(prefix):]
                require(_valid_basename(child), "unexpected nested or unsafe sprite path in stage manifest")
                child_entry = entries[key]
                require(isinstance(child_entry, list) and len(child_entry) == 3 and child_entry[0] == "file"
                        and isinstance(child_entry[2], str) and bool(SHA256_RE.fullmatch(child_entry[2])),
                        "non-regular sprite entry in stage manifest")
                sprites[child] = child_entry[2]
            require(bool(sprites), "empty bundled sprites directory in stage manifest")
            expected[base] = sprites
    require(_valid_seeded_b(expected), "incomplete bundled characters inventory in stage manifest")
    return expected


def _valid_w1_oracle(oracle, seeded_b):
    expected_keys = {"aStateSha256", "aCloneStateSha256", "bStateSha256",
                     "aCharacters", "bCharacters", "residueCleared"}
    if not (isinstance(oracle, dict) and set(oracle) == expected_keys):
        return False
    if not all(isinstance(oracle[k], str) and bool(SHA256_RE.fullmatch(oracle[k]))
               for k in ("aStateSha256", "aCloneStateSha256", "bStateSha256")):
        return False
    expected_a_chars = {W1_AVATAR_CLONE: PNG_SHA, W1_AVATAR_REBIND: PNG_SHA}
    expected_b_chars = {**seeded_b, W1_AVATAR_SHARED: PNG_SHA, W1_AVATAR_REBIND: PNG_SHA}
    return (
        oracle["aCharacters"] == expected_a_chars
        and oracle["bCharacters"] == expected_b_chars
        and oracle["residueCleared"] is True
    )


def interpret_events(stdout, probe, expected_seeded=None):
    events = []
    failure = None
    allowed_events = {"boundary", "node", "case", "w1_lifetime", "w1_stopped", "complete", "failure"}
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
            require(isinstance(event, dict) and isinstance(event.get("event"), str)
                    and event["event"] in allowed_events,
                    "unknown supervisor event")
            events.append(event)
        except (ValueError, Refusal):
            failure = "invalid supervisor evidence"
            break

    mode = probe.get("mode", "read-only")
    if failure is not None or not stdout.endswith(b"\n"):
        return events, failure or "missing or inconsistent supervisor evidence"

    if mode == "read-only":
        expected = ["boundary", "node", "case", "case", "case", "complete"]
        if [event["event"] for event in events] == expected:
            boundary, node, *cases, complete = events
            if (_valid_boundary_and_node(boundary, node, probe, PLUGIN_SHA, None)
                    and [case.get("name") for case in cases] == CASES
                    and [case.get("http") for case in cases] == HTTP_STATUS
                    and all(case.get("integrity") == {
                        "pngSha256": PNG_SHA, "sidecarAbsent": True, "entrySha256": PLUGIN_SHA,
                    } for case in cases)
                    and all(case.get("shutdown") == "SIGTERM, exit 0, port released" for case in cases)
                    and complete == {"event": "complete", "entrySha256": PLUGIN_SHA}):
                return events, None
        return events, "missing or inconsistent supervisor evidence"

    if mode == "w1":
        expected = ["boundary", "node", "w1_lifetime", "w1_stopped", "w1_lifetime", "complete"]
        if [event["event"] for event in events] == expected:
            boundary, node, life1, stopped, life2, complete = events
            seeded_b = life1.get("seededBCharacters")
            ids1 = life1.get("ids")
            ids2 = life2.get("ids")
            o1 = life1.get("oracle")
            o2 = life2.get("oracle")
            if (_valid_boundary_and_node(boundary, node, probe, W1_PLUGIN_SHA, "w1")
                    and life1.get("lifetime") == 1
                    and life1.get("entrySha256") == W1_PLUGIN_SHA
                    and life1.get("shutdown") == "SIGTERM, exit 0, port released"
                    and _valid_seeded_b(seeded_b)
                    and (expected_seeded is None or seeded_b == expected_seeded)
                    and _valid_uuid_map(ids1, ("aCardId", "aCharId", "aCloneId", "bCardId", "bCharId"))
                    and life1.get("steps") == W1_LIFE1_STEPS
                    and _valid_w1_oracle(o1, seeded_b)
                    and stopped.get("entrySha256") == W1_PLUGIN_SHA
                    and stopped.get("ids") == ids1
                    and stopped.get("oracle") == o1
                    and life2.get("lifetime") == 2
                    and life2.get("entrySha256") == W1_PLUGIN_SHA
                    and life2.get("shutdown") == "SIGTERM, exit 0, port released"
                    and _valid_uuid_map(ids2, ("aCardId", "aCharId", "aChar2Id", "aCloneId", "bCardId", "bCharId"))
                    and all(ids2[k] == ids1[k] for k in ids1)
                    and life2.get("steps") == W1_LIFE2_STEPS
                    and _valid_w1_oracle(o2, seeded_b)
                    and o2["aStateSha256"] != o1["aStateSha256"]
                    and o2["aCloneStateSha256"] == o1["aCloneStateSha256"]
                    and o2["bStateSha256"] == o1["bStateSha256"]
                    and complete == {"event": "complete", "mode": "w1", "entrySha256": W1_PLUGIN_SHA}):
                return events, None
        return events, "missing or inconsistent supervisor evidence"

    return events, "unknown qualification mode"


def interrupt(_signal, _frame):
    raise InterruptedError


def run_sandbox(args, parent, stage_fd, before, parent_fd, mode="read-only"):
    manifest = read_regular(parent_fd, "manifest.json", MANIFEST_LIMIT)
    require(sha(manifest) == args.manifest_sha256 and manifest == before, "stage manifest differs")
    expected_seeded = None
    if mode == "w1":
        expected_seeded = expected_w1_seeded(stage_fd, json.loads(before)["entries"])
    canary = read_regular(parent_fd, "boundary-canary.txt", 4096)
    require(bool(canary) and sha(canary) == args.canary_sha256, "host canary hash differs")
    with open_directory(str(Path(__file__).parent.absolute())) as script_dir:
        script = read_regular(script_dir, "supervisor.py", SUPERVISOR_SOURCE_LIMIT)
    require(sha(script) == args.supervisor_sha256, "reviewed supervisor hash differs")

    probe = {
        "namespaces": {name: os.readlink(f"/proc/self/ns/{name}") for name in NAMESPACES},
        "stage": identity(stage_fd),
        "usr": check_usr(),
        "canary": parent + "/boundary-canary.txt",
        "nodeSha256": args.node_sha256,
        "supervisorSha256": args.supervisor_sha256,
    }
    if mode != "read-only":
        probe["mode"] = mode
    script_fd = os.memfd_create("g6-supervisor", os.MFD_CLOEXEC)
    with ExitStack() as stack:
        stack.callback(os.close, script_fd)
        with os.fdopen(os.dup(script_fd), "wb") as out:
            out.write(script)
        os.lseek(script_fd, 0, os.SEEK_SET)
        sync_read, sync_write = os.pipe()
        stack.callback(os.close, sync_read)
        argv = build_argv(stage_fd, script_fd, sync_write, probe)
        try:
            runtime = verify_runtime(args, argv)
            require_open_path(stage_fd, args.stage)
            check_stage_mounts(args.stage)
            no_nested_mounts("/usr", host_mountpoints())
            proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, cwd="/", env={}, close_fds=True,
                                    pass_fds=(stage_fd, script_fd, sync_write), start_new_session=True)
        finally:
            os.close(sync_write)
        with proc.stdout, proc.stderr:
            streams, failure, lifetime_closed = collect(proc, sync_read, 15 * 60)

    events, evidence_failure = interpret_events(streams["stdout"], probe, expected_seeded=expected_seeded)
    if proc.returncode != 0:
        failure = failure or "sandbox exited with failure"
    if streams["stderr"]:
        failure = failure or "unexpected sandbox diagnostics"

    audits = {"stageUnchanged": False, "canaryUnchanged": False}
    try:
        audits["stageUnchanged"] = stage_manifest(stage_fd, args.stage, mode) == before
        audits["canaryUnchanged"] = sha(read_regular(parent_fd, "boundary-canary.txt", 4096)) == args.canary_sha256
    except (OSError, Refusal):
        pass
    failure = failure or evidence_failure
    if not all(audits.values()):
        failure = failure or "post-run input audit failed"
    result = {
        "status": "FAIL" if failure else "PASS",
        "failure": failure,
        "st": {"commit": ST_COMMIT, "tree": ST_TREE, "manifestSha256": args.manifest_sha256},
        "runtime": runtime,
        "hostNamespaces": probe["namespaces"],
        "sandboxExit": proc.returncode,
        "sandboxPipesClosed": lifetime_closed,
        "sandboxStderrBytesRetained": len(streams["stderr"]),
        "observations": events,
        **audits,
    }
    if mode != "read-only":
        result["mode"] = mode
    print(json.dumps(result, sort_keys=True), flush=True)
    return int(failure is not None)


def run_read_only(args, parent, stage_fd, before, parent_fd):
    return run_sandbox(args, parent, stage_fd, before, parent_fd, mode="read-only")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--manifest", action="store_true", help="inventory a prepared read-only stage only")
    mode.add_argument("--manifest-w1", action="store_true", help="inventory a prepared W1 derived stage only")
    mode.add_argument("--run-read-only", action="store_true")
    mode.add_argument("--run-w1", action="store_true")
    parser.add_argument("--stage")
    for name in ("manifest", "supervisor", "canary", "node", "python", "bwrap"):
        parser.add_argument(f"--{name}-sha256")
    args = parser.parse_args(argv)
    if not (args.run_read_only or args.run_w1 or args.manifest or args.manifest_w1):
        parser.print_help()
        return 0
    if not args.stage:
        parser.error("a dedicated --stage is required")
    qual_mode = "w1" if (args.run_w1 or args.manifest_w1) else "read-only"
    is_run = args.run_read_only or args.run_w1
    if is_run:
        for name in ("manifest", "supervisor", "canary", "node", "python", "bwrap"):
            if not re.fullmatch(r"[0-9a-f]{64}", getattr(args, f"{name}_sha256") or ""):
                parser.error(f"--{name}-sha256 must be an explicit SHA-256")
        signal.signal(signal.SIGTERM, interrupt)
    try:
        parent = stage_parent(args.stage)
        with open_directory(parent) as parent_fd:
            with descriptor("st", DIR_FLAGS, parent=parent_fd) as stage_fd:
                before = stage_manifest(stage_fd, args.stage, qual_mode)
                if args.manifest or args.manifest_w1:
                    sys.stdout.buffer.write(before)
                    return 0
                if qual_mode == "read-only":
                    return run_read_only(args, parent, stage_fd, before, parent_fd)
                return run_sandbox(args, parent, stage_fd, before, parent_fd, mode="w1")
    except Refusal as error:
        failure = str(error)
    except (KeyboardInterrupt, InterruptedError):
        failure = "launcher interrupted"
    except OSError as error:
        failure = f"host operation failed (errno={error.errno})"
    except (ValueError, subprocess.SubprocessError):
        failure = "host setup or lifecycle check failed"
    print(json.dumps({"status": "FAIL", "failure": failure}), file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
