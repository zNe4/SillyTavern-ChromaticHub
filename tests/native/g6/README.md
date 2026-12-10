# G6 owner-native read-only runbook

This candidate needs independent review before the owner authorizes preparation or execution against an exact commit, tree and input receipt. See the [G6 isolation decision](../../../docs/design/G6-isolation.md).

## Offline verification

Run the Python tests from the ChromaticHub repository root. They use synthetic observations and fixtures and require only the Python standard library.

```zsh
python3 -B -m unittest discover -s tests/native/g6 -v
```

## Prepare a fresh stage

1. In the actual ChromaticHub repository, record the independently reviewed commit and tree. Verify both with `git rev-parse "${reviewed_commit}^{commit}" "${reviewed_commit}^{tree}"` and compare them with the review. Export `tests/native/g6` from that commit into a new private directory outside the ST stage if the working copy differs. Pin the exact scripts using `git show "${reviewed_commit}:tests/native/g6/launcher.py" | sha256sum` and `git show "${reviewed_commit}:tests/native/g6/supervisor.py" | sha256sum` (brace-delimit `${reviewed_commit}` so zsh does not treat `:t` as a history modifier). Check both files against those independent pins before invoking them.
2. Record the kernel, user namespace settings, relevant mount layout, free RAM/disk, and package versions. The reviewed profile targets Arch with Bubblewrap 0.13.1, Python 3.14.10 and Node v24.22.3. Record `sha256sum /usr/bin/bwrap /usr/bin/python3 /usr/bin/node` and the versions of npm, Git and the three executables. Confirm `/bin`, `/lib` and `/lib64` resolve into `/usr`; inspect the ELF interpreter paths and normal system libraries. Treat version, binary hash or runtime assumption drift as a review stop.
3. Use a private, fresh run directory at the canonical location below. Keep the staged tree quiescent from manifest generation through the end of verification. Keep the acquisition Git repository, logs, canary and manifest outside `st`. Select unique run IDs and evidence names. Complete the sequence in zsh only after adding the approved `reviewed_commit` and `launcher` variables. The launcher path names the independently pinned script.

```zsh
setopt ERR_EXIT PIPE_FAIL NO_CLOBBER
umask 077
repo="$HOME/Desktop/Utils/chromatic-hub"
st_commit=06bde939fb1e9c4c8d8641d810f0a916b5bce127
st_tree=9218207b1e3bfe78224afe10e71ece3b8e79f572
inputs="$HOME/.local/state/chromatic-hub/g6-inputs"
mkdir -p -- "$inputs"
test "$(realpath -- "$inputs")" = "$inputs"
prep=$(mktemp -d "$inputs/g6-XXXXXXXX")
stage="$prep/st"
mkdir -- "$stage" "$prep/upstream" "$prep/npm-home" "$prep/npm-cache"

stgit() {
  env -i PATH=/usr/bin HOME="$prep/npm-home" GIT_CONFIG_NOSYSTEM=1 \
    GIT_CONFIG_GLOBAL=/dev/null GIT_TERMINAL_PROMPT=0 git "$@"
}
stgit -C "$prep/upstream" init -q
stgit -C "$prep/upstream" fetch --depth=1 https://github.com/SillyTavern/SillyTavern.git "$st_commit"
test "$(stgit -C "$prep/upstream" rev-parse FETCH_HEAD)" = "$st_commit"
test "$(stgit -C "$prep/upstream" rev-parse 'FETCH_HEAD^{tree}')" = "$st_tree"
stgit -C "$prep/upstream" read-tree "$st_commit"
stgit -C "$prep/upstream" checkout-index --all --prefix="$stage/"
sha256sum "$stage/.npmrc" "$stage/package-lock.json" "$stage/server.js"
```

Compare the three file hashes against the constants in the reviewed launcher before installation. The pinned upstream `.npmrc` sets `ignore-scripts=true` and other package acquisition controls. Review the pinned dependency inputs, then run this separately authorized preparation command with a clean environment, two distinct empty private `0600` npm user and global configuration files (preparation amendment `G6-R1-P-A1`, required because npm 12.2.3 rejects reusing one source path such as `/dev/null` for multiple config layers) and the untouched lockfile. Verify both private npm configuration files are distinct regular files with mode `0600` and zero bytes before and after installation, and verify the effective npm configuration comes from the pinned upstream `.npmrc` with its controls unchanged. The npm version must support the reviewed project's configuration. Record installation output privately, and stop on unsupported configuration, an install failure or unexpected changes.

```zsh
install -m 0600 /dev/null "$prep/npm-user.npmrc"
install -m 0600 /dev/null "$prep/npm-global.npmrc"
stat -c '%d:%i %a %s %F %n' "$prep/npm-user.npmrc" "$prep/npm-global.npmrc"
(
  cd -- "$stage"
  env -i HOME="$prep/npm-home" PATH=/usr/bin \
    npm config --userconfig="$prep/npm-user.npmrc" --globalconfig="$prep/npm-global.npmrc" \
    get ignore-scripts min-release-age allow-directory allow-file allow-git
  env -i HOME="$prep/npm-home" PATH=/usr/bin \
    npm ci --userconfig="$prep/npm-user.npmrc" --globalconfig="$prep/npm-global.npmrc" \
    --cache="$prep/npm-cache" --no-audit --no-fund
) > "$prep/npm.log" 2>&1
stat -c '%d:%i %a %s %F %n' "$prep/npm-user.npmrc" "$prep/npm-global.npmrc"
stgit --git-dir="$prep/upstream/.git" --work-tree="$stage" \
  diff --no-ext-diff --no-textconv --exit-code "$st_commit" --
stgit --git-dir="$prep/upstream/.git" --work-tree="$stage" \
  status --short --untracked-files=normal --ignored=matching

mkdir -- "$stage/plugins/chromatic-hub"
git -C "$repo" archive "$reviewed_commit" index.mjs src > "$prep/plugin.tar"
tar -xf "$prep/plugin.tar" -C "$stage/plugins/chromatic-hub"
(
  cd -- "$stage/plugins/chromatic-hub"
  sha256sum index.mjs src/*.mjs
)
```

Review the staged tree. The upstream `data/.gitkeep` is an empty tracked placeholder. The shipping plugin is the sole added plugin. The only expected dependency additions are npm-generated files under `node_modules`, including its internal lock metadata and relative `.bin` links. Document the actual additions and symlinks. Stop if the stage contains credentials, local configuration, actual ST data, browser state, Git metadata, unsafe links, special files or nested mounts. Preserve the Git tree and lock verification, acquisition and install commands, runtime and plugin hashes, dependency notes and limitations in the owner preparation receipt.

```zsh
head -c 32 /dev/urandom > "$prep/boundary-canary.txt"
env -i HOME="$HOME" PATH=/usr/bin /usr/bin/python3 -I -B "$launcher" \
  --manifest --stage "$stage" > "$prep/manifest.json"
sha256sum "$prep/manifest.json" "$prep/boundary-canary.txt"
```

Record those digests independently in the receipt. The canary is synthetic and is a sibling of the stage, outside the mounted source. The manifest covers all staged entries, regular-file hashes, modes and literal safe relative symlink targets. Its digest must come from the receipt at launch. The separately verified upstream Git tree, tracked-file check and pinned lock establish source provenance.

## Execute the read-only suite

After separate owner authorization, run the execution procedure in an explicitly selected `zsh` session (do not paste zsh-specific `setopt`/`print` blocks into Bash), using the preparation receipt for every digest below. Recheck the candidate commit, tree, launcher and supervisor hashes, and keep the evidence destination private. Select fresh, unused output paths for each attempt (`test ! -e ...` with `NO_CLOBBER` and `umask 077`). Placeholders are variables to set from the receipt.

Keep source contents and relevant host mount topology quiescent throughout execution. Do not mount or unmount beneath the exposed source trees, perform system updates affecting them or modify the stage during the run. The `/usr`, `/st` and six device-node binds can receive host mount events. The startup inspection records the topology and propagation fields it sees at that moment. It provides no protection against subsequent arbitrary host mount changes.

Terminal output is expected to remain silent while the launcher runs because structured JSON and diagnostics are redirected to files; wait for completion within the existing deadlines (15 minutes overall, 5 minutes per ST startup, 10 seconds per HTTP request, 15 seconds per graceful shutdown). Capture and record the launcher exit status immediately after `launcher.py` returns (before any fallible post-run integrity checks) so `ERR_EXIT` cannot discard it:

```zsh
launcher_rc=0
env -i HOME="$HOME" PATH=/usr/bin /usr/bin/python3 -I -B "$launcher" \
  --run-read-only --stage "$stage" \
  --manifest-sha256 "$manifest_sha" --canary-sha256 "$canary_sha" \
  --supervisor-sha256 "$supervisor_sha" --bwrap-sha256 "$bwrap_sha" \
  --python-sha256 "$python_sha" --node-sha256 "$node_sha" \
  > "$prep/read-only.json" 2> "$prep/read-only.diagnostics" || launcher_rc=$?
print -r -- "launcher_exit=$launcher_rc" > "$prep/read-only.exit"
```

Require exit 0 and `PASS` with the boundary observations, all three HTTP cases, both integrity audits, and normal shutdown and port release. The supervisor checks six namespace IDs, the exact environment including `PWD=/work`, the fixed mount topology, the source and canary probes, loopback, credentials and inherited streams before Node starts. The `canaryInaccessible` result records that the canary path failed to resolve inside the sandbox with `ENOENT` or `ENOTDIR`. A permission-denied result fails the check. The supervisor runs disabled and enabled single-user cases, then an enabled multi-user case with the pinned ST default account and standard login and CSRF middleware. ST skips default content seeding so each character directory contains only its fixed, equivalent 68-byte synthetic PNG. Record observed runtime, filesystem and lifecycle behavior for this run, including temporary files and any startup write constraint. For the original evidence, see the [G5 acceptance record](../../../docs/acceptance/H01-B3-D2-D-G5-native-read-only-acceptance.md).

The process deadline is 15 minutes, with up to five minutes per startup and 10 seconds per HTTP request. Each normal ST shutdown gets 15 seconds before forced termination. The private mount ceilings are 2 GiB for `/work` and 512 MiB for `/tmp`. The launcher and supervisor drain output continuously with bounded retention and emit only structured observations and fixed diagnostics.

### Diagnostic evidence and lifecycle policy (G6-R2 / G6-R3)

In `G6-R1-N01`, the effective isolation boundary, Node runtime, teardown and input-preservation checks passed, but the `disabled` SillyTavern case failed with only a generic log classification and `"SillyTavern cleanup check failed"` because `ServerLog` discarded startup output and matching markers and repeated `log.check()` aborted cleanup inspection. G6-R2 added bounded startup failure diagnostics and independent cleanup observation, and `G6-R2-N02-A1` then showed that unrestricted substring matching for `eacces` falsely matched SillyTavern's configuration key `'logging.enableAccessLog'` during startup config initialization (while effective boundary, Node, teardown, independent cleanup and input-preservation checks passed, HTTP and normal graceful-shutdown properties remained unqualified). G6-R3 refines filesystem error-code matching without disabling markers, whitelisting ST properties, widening the sandbox or weakening teardown guarantees:

- Continuous draining, the 8 MiB fail-closed workload log ceiling, the original error classifications and the existing phrase markers (`read-only file system`, `plugin loading failed`, `a critical error has occurred`, `uncaught exception`) remain unchanged.
- Filesystem error codes (`EACCES`, `EROFS`, `ENOSPC`) are matched case-insensitively as complete ASCII identifier tokens (`[A-Za-z0-9_]`), deferring any candidate ending at a streaming chunk boundary until the next byte or EOF confirms its right boundary.
- During startup only, `ServerLog` retains bounded excerpts (beginning, recent tail and context around the first matching failure marker) within a fixed small memory budget, records the matched marker, total byte count and whether excerpts omit output (distinct from exceeding the 8 MiB log limit), strips terminal escapes, redacts sensitive startup values and enforces per-excerpt JSON byte ceilings so structured failure evidence stays well within the launcher's 64 KiB stream limit without new mounts or raw stdout dumps.
- Startup text capture stops and clears before HTTP requests begin so HTTP bodies, cookies, CSRF tokens, credentials and post-startup log text are never exported.
- Cleanup and lifecycle checks (whether SillyTavern had already exited, whether SIGTERM was sent, child exit status and any forced SIGKILL, log reader and pipe closure, port release, remaining process scope and specific cleanup failures or unperformable checks) are observed independently of a failed log check and reported separately from the primary workload failure. Normal-success requirements (graceful SIGTERM exit `0`, log closure, port release, clean process scope) remain strict, an already-exited or forcibly terminated process is never reported as a graceful shutdown, and a primary failure remains `FAIL` even if cleanup succeeds.

Manual interruption ends this attempt. The launcher terminates its Bubblewrap monitor and checks closure of the reaper's lifetime pipe and the capture pipes. On any failure or interruption, retain the evidence and verify the exact launched run has exited before considering another attempt. Never kill unrelated processes or widen the profile to make startup pass. Record missing or incomplete cleanup evidence explicitly.

Preserve the stage and receipts pending owner assessment. Any cleanup is limited to explicitly selected disposable paths after owner approval. Keep the archive, recovery ZIP, patch and original evidence. Tmpfs supports child restarts within one sandbox. G6-W, power-loss durability, write activation and publication have separate gates.
