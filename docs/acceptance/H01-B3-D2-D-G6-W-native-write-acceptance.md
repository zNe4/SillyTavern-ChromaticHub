# ChromaticHub — H01-B3-D2-D G6-W Native Write & Target-Filesystem Acceptance

**Decision:** OWNER-ACCEPTED AND PUBLISHED (`G6-W1-N01` native tmpfs write qualification accepted 2026-12-10; `G6-W2` Arch target-filesystem component qualification and closeout accepted and authorized for publication to `origin/main` 2026-12-10; production write activation remains separately gated)
**Date:** 2026-12-10
**Mission:** G6-W (`G6-W1-N01` + `G6-W2` final closeout)
**Authority:** Project owner executed `G6-W1-N01` in an explicitly selected `zsh` session against the independently reviewed G6-W1-R1 candidate (`5deb13fe6d251ddd30dd2f3aa584a64cf4815602`, tree `2c09399065c0eda5c452bae94f153486cdb5db59`) and accepted it on 2026-12-10 (verbatim: “Accepted.”). Owner authorized `G6-W2` target-filesystem component qualification, reviewed the closeout archive, gave final G6-W acceptance, and authorized ordinary fast-forward publication from `a01` to `origin/main`.
**Scope:** Disposable native SillyTavern HTTP sidecar write qualification on private tmpfs (using a test-only one-line derived staged entrypoint) plus real Arch `ext4` target-filesystem component tests for `SidecarFileStore` and `SidecarController`, and the offline manual recovery runbook. Shipping `index.mjs` remains strictly `writeEnabled = false`; no production write activation is authorized by this record.

## 1. Reviewed Candidate, Runtime and Pinned Inputs

| Component | Verified Identity |
|---|---|
| ChromaticHub repository | `zNe4/SillyTavern-ChromaticHub` |
| Development branch | `a01` (`origin/main` is `f2ba0a85e99b2c0cdf4134de9663c16ff5d19f4c`; stale local `main` ref remains `6af0aadb5860d0fb9d1f1b5e6ba5583dd3f3dc86`) |
| Accepted G6-W1-R1 commit | `5deb13fe6d251ddd30dd2f3aa584a64cf4815602` |
| Accepted G6-W1-R1 tree | `2c09399065c0eda5c452bae94f153486cdb5db59` |
| Independent review (`INDEPENDENT-IMPLEMENTATION-REVIEW-R1.md`) | **PASS**, SHA-256 `07fb8d8ae308681508d099ad758272bea916a2696c1c90e0a1631eea4e695427` |
| Reviewed `tests/native/g6/launcher.py` SHA-256 | `69765788bbda990475f3d8b8bbc9794cc379e069e0ce89af1cd3452be3833e62` |
| Reviewed `tests/native/g6/supervisor.py` SHA-256 | `591f3f3a34eaaaef5788036bf3fd6e8c9f2958f686518aa80b1108ff348413ad` (`68,954` bytes; `SUPERVISOR_SOURCE_LIMIT = 128 KiB`, `STREAM_LIMIT = 64 KiB` unchanged) |
| Shipping `index.mjs` SHA-256 | `605c596fa191a382d8ae4e59608319183bd115df3c2536942830d054d6e7c908` (`const writeEnabled = false;` unchanged) |
| Test-only W1 derived staged `index.mjs` SHA-256 | `7adab10b579c01c3b3bfe91c30b8b61ad7e0a16fb6369e3e274cbbc19ee62c66` (single-line substitution on line 44 only; product files digest `535ed99bc90f2d4115b62849198e7f6fdc47d4d9ef079167ff9146d447482fc2`) |
| Pinned SillyTavern upstream | Commit `06bde939fb1e9c4c8d8641d810f0a916b5bce127`, tree `9218207b1e3bfe78224afe10e71ece3b8e79f572` |
| Original N04 stage manifest SHA-256 (preserved untouched) | `f1717f53860b6c9bbb9f8b4d7be5c15d4d41a299d922f69669b4bed665544811` (`~/.local/state/chromatic-hub/g6-inputs/g6-eYIiBfLz/st`) |
| W1 derived stage manifest SHA-256 (`28,397` entries; 1-entry delta) | `40a081c758548978869420ed481b1b44f04ebf323c688c4de6657f4222e982e0` (`~/.local/state/chromatic-hub/g6-inputs/g6-w1-yk9n9OL5/st`) |
| W1 synthetic host canary SHA-256 | `1ea783fa52c618afeb6b0ab678720f01d9eb48cc01572fc14304989d9ca7336a` |
| Host runtime (zero drift vs N04) | Arch Linux, Kernel `7.3.7-arch1-1`, `glibc 2.44+r95+ga19add984c22-1` |
| Bubblewrap binary | `bubblewrap 0.13.1`, SHA-256 `33516b9cd1fa6432307ad71f23765fa30604b0a8d769dac0d2ba054e85aeec83` |
| Python binary | `Python 3.14.10`, SHA-256 `2f02aa4f93265e0ad19d8ffaaef9703d515921c14474a451b8e2d83c583ca233` |
| Node binary | `v24.22.3` (`nodejs-lts-krypton 24.22.3-3`), SHA-256 `2fab0e492e7bb8a14511b9239edaa1d1743aecca70ee39bf7986d1227bb23acc` |

## 2. Native Write Qualification (`G6-W1-N01`) — PASS, Owner-Accepted

`G6-W1-N01` executed once in an explicitly selected `zsh` session under the unchanged Bubblewrap private tmpfs isolation profile (`build_argv`, mount topology, namespaces, deadlines, and read-only mode untouched).

### Launcher, Teardown and Evidence Digests

Evidence root: `~/.local/state/chromatic-hub/g6-inputs/g6-w1-yk9n9OL5/`

- `G6-W1-N01.json` (`20,098` bytes): `6a83546bf48dcdc36c7899d40a72a19cdb40755d077816d2f6bc8c55199ce984`
- `G6-W1-N01.diagnostics` (`0` bytes): `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`
- `G6-W1-N01.exit` (`launcher_exit=0`): `2be80f38652d956efb719bca616bba2884e76d3c7c32a7e59eef1885442aafea`
- Structured result: `status: "PASS"`, `failure: null`, `mode: "w1"`, `sandboxExit: 0`, `sandboxPipesClosed: true`, `sandboxStderrBytesRetained: 0`, `stageUnchanged: true`, `canaryUnchanged: true`.
- Exact 6-event sequence verified: `boundary`, `node`, `w1_lifetime` (lifetime 1), `w1_stopped`, `w1_lifetime` (lifetime 2), `complete`.

### Isolation Boundary and Native Scenario Observations

- **Boundary:** Six distinct sandbox namespaces (`ipc:[4026533078]`, `mnt:[4026533076]`, `net:[4026533094]`, `pid:[4026533093]`, `user:[4026533680]`, `uts:[4026533077]`), `canaryInaccessible: true`, `sourceCreateErrno: 30` (`EROFS`), `loopback: true`, verified `stage` (`[66307, 1979570]`), `usr` (`[66307, 3670017]`), `entrySha256`, `lockSha256`, `supervisorSha256`, and `node` (`v24.22.3`).
- **Lifetime 1 (`32` verified steps, graceful `SIGTERM, exit 0, port released`):**
  - Authentication and CSRF denial (`403` on anonymous, missing CSRF, invalid CSRF).
  - Real `/api/users/create` creating non-admin account `g6-w1-user-b` (`403` on non-admin `/api/users/create`) with separate cookie jar and CSRF token.
  - Exact upstream bundled seeding verified independently by both supervisor and host launcher against the verified stage manifest: `default_Seraphina.png` plus `Seraphina/` containing all `28` sprite PNGs preserved untouched alongside distinct synthetic avatars (`G6_W1_Shared.png`, `G6_W1_Clone.png`, `G6_W1_Rebind.png`).
  - Serial create (`200`), duplicate create refusal (`409 ALREADY_BOUND`), add mutation (`200`), no-op update (`200`, `changed: false`, inode and canonical bytes unchanged), and stale-revision refusal (`409 REVISION_CONFLICT`, `recoverable: true`).
  - Populated two-account isolation on identical avatar basename (`G6_W1_Shared.png`) with distinct UUIDv4 `cardId`s (`aCardId: b26a8aa7-4c00-41c6-be6c-bf2a275a97f0`, `bCardId: 820c0000-eeb2-4abb-96e2-39f5d918228f`), cross-user mutation refusal (`409 STALE_CARD_LOCATOR`), and unchanged stores.
  - Clone independence (`aCloneId: 4372e38a-f815-4b45-b1b6-1c45e58299a4`, `200`) and clone mutation leaving source unchanged.
  - Duplicate-not-rename refusal (`409 DUPLICATE_NOT_RENAME`), controlled synthetic rename creating an active orphan for User A, **G6W-R1** simultaneous orphan exclusion (`recovery-candidates` returns 1 candidate for A and `[]` with `recoveryAvailable: false` for User B on B's separate unbound avatar while A's orphan exists), and explicit orphan rebind (`200`).
  - Controlled synthetic residue (`.tmp-0123456789abcdef.tmp`, `0600`) in one User A card directory causing user-wide `503 STORAGE_UNAVAILABLE` on another healthy User A card (both resolve and mutate) while User B remained readable and completed a live mutation (`2/1 -> 3/2`), followed by verified removal of only the exact supervisor-created residue file and immediate User A access without restart (`residueCleared: true`).
- **Stopped-state oracle (`w1_stopped`):** Descriptor-coherent non-following filesystem readback while no SillyTavern process was running matched lifetime 1 identically (`aStateSha256: c7c4dfa6...`, `aCloneStateSha256: e9ca791f...`, `bStateSha256: e6f5a44d...`).
- **Lifetime 2 (`8` verified steps on identical data/config root, graceful `SIGTERM, exit 0, port released`):** Fresh logins/CSRF tokens, post-restart resolves across both accounts, fresh post-restart mutation on User A (`aChar2Id: ba704017-33bb-4a69-8a1a-18ed29fdebcc`, `aStateSha256` advanced to `912b71a0...` while `aCloneStateSha256` and `bStateSha256` remained identical), and post-restart stale refusal (`409 REVISION_CONFLICT`, `recoverable: true`).

## 3. Target-Filesystem Component Qualification (`G6-W2`) — PASS

Executed against the real Arch host disk filesystem using existing dependency-free Node suites with no product or test changes:

- **Target filesystem:** `/` on `/dev/nvme0n1p5`, `ext4`, `rw,relatime` (`22G` free; same filesystem as `/home/zzzne4` and `/home/zzzne4/.local/state/chromatic-hub`, not `tmpfs`).
- **Disposable temporary root:** `/home/zzzne4/.local/state/chromatic-hub/g6-w2-fs-fA41sDaO` (`zzzne4:zzzne4`, mode `0700`, `dev=66307`, `ino=1987555`, verified canonical `realpath` and verified `os.tmpdir()` resolution under `/usr/bin/node v24.22.3`).
- **Command:**
  ```zsh
  TMPDIR="/home/zzzne4/.local/state/chromatic-hub/g6-w2-fs-fA41sDaO" \
    /usr/bin/node --test tests/sidecar-file-store.test.mjs tests/sidecar-controller.test.mjs
  ```
- **Result:** Exit `0` — **`158/158` tests passed** across `15` suites (`0` failed, `0` cancelled, `0` skipped, `0` todo, `4700.83 ms`).
- **Post-test disposable-directory inventory:** Empty (`.` and `..` only; zero leftover fixture files).
- **Retained evidence:** `.private-reviews/G6-W/G6-W2-TARGET-FS-TEST.log` (SHA-256 `f81a4b1001402a515ebeaa76d36283765d5463d0d073d333bc8506c93c87a9fa`) and `.private-reviews/G6-W/G6-W2-TARGET-FS-RECEIPT.md`.

## 4. Integrated HTTP Semantics

As verified in [src/sidecar-http-adapter.mjs](../../src/sidecar-http-adapter.mjs), [src/sidecar-controller.mjs](../../src/sidecar-controller.mjs), and `G6-W1-N01`:

- `POST .../create` and `POST .../clone` return HTTP `200` with `{ ok: true, changed: true, value: { status: "BOUND", ... } }`.
- Overlapping HTTP mutations for the same user (or when global/per-user admission caps are reached) may return `503 SERVICE_BUSY` at the admission gate before controller dispatch.
- Stale admitted mutating operations return `409 REVISION_CONFLICT` (`recoverable: true`) without modifying canonical bytes.
- All plugin responses set `Cache-Control: no-store`.
- See the [Manual Sidecar Recovery Runbook](../process/SIDECAR-MANUAL-RECOVERY.md) for offline recovery procedures covering leftover temporary residue, incomplete UUID directories, uncertain writes followed by restart, and corrupt/unsupported/conflicting records.

## 5. Acceptance Limits and Non-Claims

This acceptance covers **only** the reviewed G6-W1 tmpfs native qualification (`G6-W1-N01`), the Arch `ext4` target-filesystem component test run (`G6-W2`), and the offline manual recovery runbook. It does **not** establish or authorize:

- **Physical power-loss durability** or exhaustive abrupt-crash recovery at every intermediate write/rename/`fsync` stage (fault-injection tests exercise modeled outcomes on real `ext4`, not physical power cuts).
- **Android/Termux** filesystem or runtime qualification.
- **Browser or card-editor autosave integration**, concurrent-tab card writes, or native card PNG mutation.
- **Production write activation** (`index.mjs` remains hardcoded `writeEnabled = false`, SHA-256 `605c596fa191a382d8ae4e59608319183bd115df3c2536942830d054d6e7c908`; enabling writes requires a separate owner decision).
- **Local archive preservation:** `archive/g6-o-b1-r3` (`6357ef9e49c4db0012082c443ccc7b2bf19594cd`), stale local `main` (`6af0aadb5860d0fb9d1f1b5e6ba5583dd3f3dc86`), and all historical evidence remain preserved locally and unpublished.
