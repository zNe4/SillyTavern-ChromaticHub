# ChromaticHub — H01-B3-D2-D G6 Native Read-Only Acceptance

**Decision:** OWNER-ACCEPTED LOCALLY (read-only native Bubblewrap qualification only; publication separately authorized)
**Date:** 2026-12-10
**Mission:** CH-REC-B / G6-R3 (`G6-R3-N04`)
**Authority:** Project owner executed `G6-R3-N04` in an explicitly selected `zsh` session and supplied the retained evidence; ChatGPT directly inspected the uploaded archive (`e451ad3abe04f744a1ef3b1dc064e7daefff654920e9a7f9e654f9103bb4259a`) and independently recomputed the evidence digests. Verbatim owner acceptance (2026-12-10): “Sure, I accept it.”
**Scope:** Disposable native SillyTavern read-only qualification under the ratified trusted-host, isolated-workload model; no production write activation or publication.

## 1. Accepted candidate, runtime and pinned inputs

| Component | Accepted identity |
|---|---|
| ChromaticHub repository | `zNe4/SillyTavern-ChromaticHub` |
| Local acceptance branch | `a01` (published `main` remains `6af0aadb5860d0fb9d1f1b5e6ba5583dd3f3dc86`) |
| Accepted G6-R3 commit | `c8497b135c9cb3622542d186e02c8c51d79edec7` |
| Accepted G6-R3 tree | `74ce856ae6247d0b4e0d86bbf3807885a4c4b8f7` |
| Preserved local archive (`archive/g6-o-b1-r3`) | `6357ef9e49c4db0012082c443ccc7b2bf19594cd` (unaccepted as a whole) |
| Reviewed `tests/native/g6/launcher.py` SHA-256 | `a71b4bb2b856d9fefb896f3bbe29b3f1f40da639cb966edcf652651511cc1941` |
| Reviewed `tests/native/g6/supervisor.py` SHA-256 | `3c6641d13bfba305bfc08acdf85e0aa48fe387d16b15625bf56d5309632fb791` |
| Shipping `index.mjs` SHA-256 | `605c596fa191a382d8ae4e59608319183bd115df3c2536942830d054d6e7c908` |
| Native-write policy | `const writeEnabled = false` at `index.mjs:44` (unchanged G5 pin) |
| Pinned SillyTavern source | Commit `06bde939fb1e9c4c8d8641d810f0a916b5bce127`, tree `9218207b1e3bfe78224afe10e71ece3b8e79f572` |
| Staged manifest SHA-256 | `f1717f53860b6c9bbb9f8b4d7be5c15d4d41a299d922f69669b4bed665544811` |
| Synthetic host canary SHA-256 | `35f1ffa1d25c75ba57428d5f3883df2550ff8dfda84eb07a3acc505fbca97824` |
| Synthetic disposable PNG SHA-256 | `431ced6916a2a21a156e38701afe55bbd7f88969fbbfc56d7fe099d47f265460` (`G6_Disposable.png`, 68 bytes) |
| Authorized host runtime (`G6-R2-N02-A1` snapshot) | Arch Linux, Kernel `7.3.7-arch1-1`, `glibc 2.44+r95+ga19add984c22-1` |
| Bubblewrap binary | `bubblewrap 0.13.1`, SHA-256 `33516b9cd1fa6432307ad71f23765fa30604b0a8d769dac0d2ba054e85aeec83` |
| Python binary | `Python 3.14.10`, SHA-256 `2f02aa4f93265e0ad19d8ffaaef9703d515921c14474a451b8e2d83c583ca233` |
| Node binary | `v24.22.3` (`nodejs-lts-krypton 24.22.3-3`), SHA-256 `2fab0e492e7bb8a14511b9239edaa1d1743aecca70ee39bf7986d1227bb23acc` |
| Private evidence directory | `~/.local/state/chromatic-hub/g6-inputs/g6-eYIiBfLz/` |

## 2. Independent review and offline verification — PASS

- Independent Claude review of G6-R3 (`c8497b135c9cb3622542d186e02c8c51d79edec7`, tree `74ce856ae6247d0b4e0d86bbf3807885a4c4b8f7`): **PASS**.
- Offline Python test suite (`python3 -B -m unittest discover -s tests/native/g6 -v`): **32/32 passed**.
- Independent randomized verification of streaming ASCII identifier-token matching: **20,000** streams, zero mismatches.
- Complete `G6-R2-N02-A1` startup replay: **2,000** random chunkings, zero false positives.

## 3. Native read-only execution (`G6-R3-N04`) — PASS

`G6-R3-N04` executed once in an explicitly selected `zsh` session against the reviewed candidate, pinned stage and authorized runtime snapshot.

### Overall launcher and teardown receipt

- Launcher exit: `0` (`G6-R3-N04.exit`: `launcher_exit=0`, `mounts_unchanged=true`, `input_preservation=PASS`, `lingering_processes=none`).
- Structured result (`G6-R3-N04.json`): `status: "PASS"`, `failure: null`, `sandboxExit: 0`, `sandboxPipesClosed: true`, `sandboxStderrBytesRetained: 0`, `stageUnchanged: true`, `canaryUnchanged: true`.
- Diagnostics file (`G6-R3-N04.diagnostics`): `0` bytes.
- Supervisor emitted the complete expected event sequence: `boundary`, `node`, `case` (`disabled`), `case` (`enabled`), `case` (`multi-user`), `complete`.

### Isolation boundary and runtime checks

- **Namespaces:** all six sandbox namespaces (`ipc:[4026533021]`, `mnt:[4026533018]`, `net:[4026533023]`, `pid:[4026533022]`, `user:[4026533937]`, `uts:[4026533019]`) were distinct from host namespaces (`ipc:[4026531839]`, `mnt:[4026531832]`, `net:[4026531833]`, `pid:[4026531836]`, `user:[4026531837]`, `uts:[4026531838]`).
- **Mounts:** fixed profile verified with private tmpfs mounts (`/`, `/dev`, `/tmp`, `/work`, `/supervisor.py`), private `/proc` and `/dev/pts`, and receive-only slave propagation only on `/usr` and `/st` (`master:1`, `ro,nosuid,nodev`) and the six `/dev/{null,zero,full,random,urandom,tty}` binds (`master:2`).
- **Boundary probes:** `canaryInaccessible: true`, `sourceCreateErrno: 30` (`EROFS`), `loopback: true`, verified `stage` (`[66307, 1579179]`) and `usr` (`[66307, 3670017]`) identities, verified `lockSha256` (`5ee4095a82d2b326e30290480b33529553cba60d2f418bc086ed3c08d874d888`), `entrySha256` and `supervisorSha256`.
- **Node identity (`event: "node"`):** `version: "v24.22.3"`, `sha256: "2fab0e492e7bb8a14511b9239edaa1d1743aecca70ee39bf7986d1227bb23acc"`.

### HTTP cases, integrity audits and lifecycle

Every case passed pre- and post-case fixture integrity (`pngSha256`: `431ced6916a2a21a156e38701afe55bbd7f88969fbbfc56d7fe099d47f265460`, `sidecarAbsent: true`, `entrySha256`: `605c596fa191a382d8ae4e59608319183bd115df3c2536942830d054d6e7c908`) and graceful shutdown (`SIGTERM, exit 0, port released`) with clean process scope:

| Case | Probe / POST route | Observed HTTP | Checked response / headers | Result |
|---|---|---:|---|---|
| `disabled` | `resolve` | 503 | `code: "HTTP_DISABLED"` | PASS |
| `enabled` | `resolve` | 200 | `code: "UNBOUND"`, `Cache-Control: no-store` | PASS |
| `enabled` | `recovery-candidates` | 200 | `candidateCount: 0`, `Cache-Control: no-store` | PASS |
| `enabled` | `create`, `mutate`, `rebind`, `clone` | 403 | `code: "WRITES_DISABLED"` (all 4 routes) | PASS |
| `enabled` | `missing-csrf`, `invalid-csrf` | 403 | Rejected by SillyTavern CSRF middleware | PASS |
| `multi-user` | `anonymous` (`resolve` without login) | 403 | Rejected by SillyTavern auth middleware | PASS |
| `multi-user` | `login` (`/api/users/login`, `default-user`) | 200 | Session authenticated | PASS |
| `multi-user` | `resolve` (authenticated + fresh CSRF) | 200 | `code: "UNBOUND"`, `Cache-Control: no-store` | PASS |

Final `complete` event confirmed `entrySha256: "605c596fa191a382d8ae4e59608319183bd115df3c2536942830d054d6e7c908"`.

## 4. Historical reconciliation

All prior native attempts and receipts remain preserved in `~/.local/state/chromatic-hub/g6-inputs/g6-eYIiBfLz/`:

- **`G6-R1-N01` (`FAIL`):** Effective boundary, Node, teardown and input-preservation checks passed; failed during `disabled` ST startup with generic diagnostics and an aborted cleanup check. Cause remained unidentified from N01's limited evidence, motivating G6-R2.
- **`G6-R2-N02` (`BLOCKED`):** Stopped at preflight due to legitimate host runtime drift (`nodejs-lts-krypton 24.22.3-3`, Kernel `7.3.7-arch1-1`, `glibc 2.44+r95+ga19add984c22-1`).
- **`G6-R2-N02-A1` (`FAIL`):** Executed under the owner-authorized refreshed runtime snapshot. Boundary, Node, teardown, independent cleanup (`cleanupOk: true`, `gracefulShutdown: false`) and input preservation passed. Complete 3,064-byte startup diagnostics identified the exact cause: case-insensitive substring matching for `eacces` falsely matched SillyTavern's configuration key `'logging.enableAccessLog'` at byte offset `1452`.
- **`G6-R3` (review `PASS`):** Corrected `EACCES`/`EROFS`/`ENOSPC` matching to streaming ASCII identifier-token boundaries without disabling markers or whitelisting ST properties.
- **`G6-R3-N03` (interrupted, not a qualification):** Interrupted by the owner after accidentally running the procedure in Bash and cancelling it after a few seconds. Retained `G6-R3-N03.json` (`9ac3149bef0b59b026797b3c92f9c80c82660d12dad6ec2aa6413ed3450ef824`) records `status: "FAIL"`, `failure: "launcher interrupted"`, `sandboxExit: -15`, passed `boundary` and `node` events, `sandboxPipesClosed: true`, `sandboxStderrBytesRetained: 0`, and `stageUnchanged: true` / `canaryUnchanged: true`. Its external `.exit` receipt is incomplete. A subsequent `zsh` invocation returned almost immediately, consistent with the procedure's evidence-freshness checks (not a directly observed shell trace). N03 was not an R3 implementation failure and is not counted as an additional qualification.
- **`G6-R3-N04` (`PASS`, owner-accepted):** Single coherent native execution in explicitly selected `zsh`; accepted by the owner on 2026-12-10.

## 5. Retained private evidence digests

Evidence root: `~/.local/state/chromatic-hub/g6-inputs/g6-eYIiBfLz/`

- `G6-R3-N04.json`: `83df1d16da687aed8be5afd3a9ab3d62396111bf47c6800346d0106bddad2ebb`
- `G6-R3-N04.diagnostics`: `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`
- `G6-R3-N04.exit`: `166b9f8599f261fb4b3f2f8a61c4e3cf60669d75194bee02fc5a59c2808d7baa`
- Uploaded N04 archive (independently inspected by ChatGPT): `e451ad3abe04f744a1ef3b1dc064e7daefff654920e9a7f9e654f9103bb4259a`
- `G6-R3-N03.json` (preserved interrupted attempt): `9ac3149bef0b59b026797b3c92f9c80c82660d12dad6ec2aa6413ed3450ef824`
- Private procedure reconciliation note: `G6-R3-N03-N04-RECONCILIATION.md` (retained locally alongside the historical receipts).

## 6. Acceptance limits

This acceptance covers **only** the reviewed read-only Bubblewrap profile under the ratified trusted-host, isolated-workload model ([G6 isolation decision](../design/G6-isolation.md)), the recorded host runtime, pinned SillyTavern stage, synthetic fixtures, observed HTTP behavior and lifecycle.

- Receive-only host mount propagation (`master:` on `/usr`, `/st`, and the six device-node binds) and quiescent-host assumptions remain in force; the startup mount inspection is a snapshot and does not protect against subsequent host mount or stage mutations.
- The synthetic canary probe verifies path unreachability (`ENOENT`/`ENOTDIR`) under the configured profile and does not prove universal security against arbitrary host interference.
- Production `writeEnabled = false` in `index.mjs` remains unchanged.
- Native sidecar mutation, independent persisted readback, restart durability, populated cross-user isolation, error/uncertainty handling and recovery, approved concurrency guarantees, power-loss durability, card-editor safety and production write activation remain **unqualified**.
- The local archive `archive/g6-o-b1-r3` (`6357ef9e49c4db0012082c443ccc7b2bf19594cd`) remains unaccepted as a whole with its original contract, evidence and historical review findings preserved.
- Publication to `main` / remote requires separate explicit owner authorization.

## 7. Next controlled mission

**G6-W — native sidecar write-path design and qualification** requires separate engineering design, independent review and explicit owner authorization before any write-lock change or native write execution. See the [G5 acceptance record](H01-B3-D2-D-G5-native-read-only-acceptance.md) and [project status](../STATUS.md).
