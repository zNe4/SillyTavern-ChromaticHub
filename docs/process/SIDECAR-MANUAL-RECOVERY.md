# ChromaticHub — Manual Sidecar Recovery Runbook

This runbook defines the conservative offline recovery procedure for ChromaticHub's per-user sidecar store (`<userRoot>/chromaticHub/cards/<cardId>/state.json`). It applies to operators recovering an affected user's sidecar store after a fail-closed error or uncertain write outcome.

> **Important:** ChromaticHub performs **no** automatic repair, residue deletion, temporary-file promotion, or ambiguous-request replay. Quarantine (`QUARANTINE_ACTIVE`) and HTTP mutator lockout (`MUTATIONS_LOCKED`) are **in-process only**; restarting SillyTavern clears in-memory lockout state but does **not** certify that a prior ambiguous write succeeded durably or rolled back cleanly.

## 1. Expected On-Disk Contract

At rest, a healthy user sidecar store satisfies all of the following (enforced by [src/sidecar-file-store.mjs](../../src/sidecar-file-store.mjs) and [src/sidecar-state.mjs](../../src/sidecar-state.mjs)):

- Hierarchy: `<userRoot>/chromaticHub/` contains only `cards/`; `cards/` contains only lowercase UUID v4 directories `<cardId>/`; each `<cardId>/` contains **only** `state.json`.
- Permissions and file types: directories are real directories (`0700`, no symlinks); `state.json` is a single-link regular file (`0600`, `nlink == 1`, no symlinks), `<= 300 KiB` (aggregate user store `<= 32 MiB`).
- Schema and serialization: compact UTF-8 canonical JSON (lexically sorted keys, no trailing newline) with `schemaVersion: 1`, `cardId` matching its parent directory name, `storageRevision >= 1`, `avatar` naming a valid basename, and `registry: { characters: [...], revision: <int>, schemaVersion: 1 }`.
- Uniqueness: no two `<cardId>` directories under the same user root may claim the same `avatar`.
- User isolation: a fault in one user's sidecar store blocks only that user's store; other users' stores remain isolated and unaffected.

## 2. Mandatory Pre-Recovery Steps (All Cases)

Perform these steps **before** modifying or moving anything in the sidecar store:

1. **Stop all writers.** Stop the SillyTavern process (and confirm no background node process or second instance is accessing `<userRoot>`). Do not issue further HTTP mutations or retries.
2. **Preserve a complete immutable backup.** Copy the entire affected `<userRoot>/chromaticHub` directory without dereferencing symlinks (`cp -a --reflink=auto`, no hardlinks) into a private backup directory (mode `0700`, outside `<userRoot>`). When recording backup digests, **do not follow symlinks**: inspect entry types first (`lstat`/`find -type f`), hash only regular files, and record any symlink target path with `readlink` rather than hashing its target. Keep this original backup directory intact and unmodified; place any files or directories moved out of the active store during recovery into a **separate** private off-store evidence directory. Never delete recovery evidence in place.
3. **Inspect read-only without following symlinks.** List `<userRoot>/chromaticHub`, `cards/`, and every `<cardId>/` directory using non-following metadata checks (`stat`, `ls -la`, `readlink`), verify an entry is a regular file before reading its bytes, and inspect valid regular `state.json` files read-only to classify which scenario below applies.
4. **Record an explicit recovery decision.** Confirm the intended state with the owner before moving any file out of the active store.

## 3. Case-Specific Offline Procedures

> **HTTP codes vs. internal diagnostic reasons:** Clients observe only the publicly exposed HTTP status and allowlisted error `code` (and, when present, an outward allowlisted `details.reason` from [src/sidecar-http-adapter.mjs](../../src/sidecar-http-adapter.mjs), such as `STORAGE_UNAVAILABLE`, `INCOMPLETE_STORE`, `QUARANTINE_ACTIVE`, or `ASSOCIATION_CONFLICT`). Finer-grained store reasons such as `DIR_RESIDUE_DETECTED`, `MISSING_STATE_JSON`, and `SYMLINK_DETECTED` are **internal** `SidecarFileStore` diagnostic reasons mapped onto public `503 STORAGE_UNAVAILABLE` responses and are confirmed during offline filesystem inspection rather than returned verbatim over HTTP.

### Case A — Valid Canonical State with Leftover Temporary Residue

- **Public HTTP response:** `503 STORAGE_UNAVAILABLE` across the affected user's sidecar store.
- **Internal store classification / on-disk symptom:** Internal `SidecarFileStore` reason `DIR_RESIDUE_DETECTED` — a leftover file (for example `.tmp-<16hex>.tmp`) sits alongside `state.json` in one `<cardId>/` directory.
- **Root cause:** A write failed before cleaning up its temporary file, or an unexpected file was placed in the card directory. `scanCardStates` fails closed whenever a `<cardId>/` directory contains more than one entry.
- **Procedure:**
  1. Complete Section 2 (writers stopped, immutable backup preserved).
  2. Verify `state.json` in the affected `<cardId>/` is a single-link regular `0600` file (not a symlink) containing valid canonical JSON (`schemaVersion: 1`, matching `cardId`, expected `avatar` and revisions).
  3. Verify the leftover `.tmp-*` entry is a regular file (do not follow symlinks) and inspect it strictly as read-only evidence to check whether it represents an uncommitted draft of a failed mutation. **Never** rename or promote a `.tmp-*` file over `state.json`.
  4. Move **only** the identified residue file out of `<userRoot>/chromaticHub/cards/<cardId>/` into the **separate** private off-store moved-evidence directory (keeping the original pre-recovery backup intact; do not destroy the residue).
  5. Complete Section 4 (post-recovery verification and restart).

### Case B — Incomplete UUID Directory with No Canonical State

- **Public HTTP response:** `503 STORAGE_UNAVAILABLE` (outward `details.reason` may report `STORAGE_UNAVAILABLE` or `INCOMPLETE_STORE`).
- **Internal store classification / on-disk symptom:** Internal `SidecarFileStore` reason `MISSING_STATE_JSON` or `INCOMPLETE_STORE` — one `<cardId>/` directory is empty or contains only a `.tmp-*` file with no `state.json`.
- **Root cause:** Initial sidecar creation failed before the atomic rename into `state.json` completed (or `state.json` was removed externally).
- **Procedure:**
  1. Complete Section 2 (writers stopped, immutable backup preserved).
  2. Check all other `<cardId>/` directories in `<userRoot>/chromaticHub/cards/` to confirm whether the target avatar is already bound elsewhere.
  3. Verify any `.tmp-*` entry is a regular file (do not follow symlinks) and inspect it read-only as unverified evidence. **Never** automatically promote a `.tmp-*` file into `state.json`.
  4. After explicit owner approval, move the entire incomplete `<cardId>/` directory (with its contents) out of `chromaticHub/cards/` into the **separate** private off-store moved-evidence directory (leaving the original backup intact).
  5. Complete Section 4. If the avatar should be bound, create a fresh binding through normal API calls after restart rather than synthesizing files by hand.

### Case C — Uncertain Write Followed by Restart

- **Public HTTP response:** `503 WRITE_UNCERTAIN` (outward `details.reason` `QUARANTINE_ACTIVE`, `READBACK_FAILED`, `READBACK_MISMATCH`, or `MALFORMED_WRITE_RESULT`), `503 MUTATIONS_LOCKED`, `500 INTERNAL_ERROR` on a mutator, or a client-side HTTP timeout / dropped connection during a mutator `POST`.
- **Critical durability boundary:** Any failure at or after atomic rename, or during post-rename readback/verification, is classified as `WRITE_UNCERTAIN` and places the user root into in-process controller quarantine (`QUARANTINE_ACTIVE`). Restarting SillyTavern clears in-memory quarantine and adapter lockout, so **observing a valid `state.json` on disk after restart does not certify that the original write's `fsync`/durability succeeded or rolled back cleanly.** Never automatically retry an ambiguous `POST` and never treat a restart as certified recovery.
- **Procedure:**
  1. Complete Section 2 (writers stopped, immutable backup preserved).
  2. Inspect every `<cardId>/` directory without following symlinks for any leftover `.tmp-*` residue (if found, handle via Case A or Case B).
  3. Inspect the affected card's regular `state.json` read-only (`storageRevision`, `registry.revision`, `avatar`, and `registry.characters`) and compare against the last known pre-mutation state and the intended mutation.
  4. Record an explicit owner determination of whether the persisted snapshot reflects the pre-mutation state or the post-mutation state (if corrupt or ambiguous, stop and follow Case D).
  5. Complete Section 4. After restarting, issue a read-only `resolve` to observe the live `storageRevision` and `registry.revision` before issuing any deliberate new mutation.

### Case D — Corrupt or Unsupported State and Duplicate Association Claims

- **Public HTTP response:** `422 INVALID_SCHEMA`, `409 UNSUPPORTED_VERSION`, `413 BYTE_LIMIT_EXCEEDED`, `409 ASSOCIATION_CONFLICT` (two `<cardId>` directories claiming the same `avatar`), or `503 STORAGE_UNAVAILABLE` (for symlinks, non-regular files, or unexpected entries under `chromaticHub/` or `cards/`, classified internally by `SidecarFileStore` as `SYMLINK_DETECTED`, `INCOMPLETE_STORE`, or `DIR_RESIDUE_DETECTED`).
- **Procedure:**
  1. Complete Section 2 (writers stopped, immutable backup preserved).
  2. **Keep the store blocked pending an explicit owner decision.** Do not auto-merge conflicting records, guess schema migrations, or overwrite corrupt files.
  3. Inspect offending entries **without following symlinks** (check `lstat`/`stat` type first; never open or dereference a symlink as `state.json`):
     - For `UNSUPPORTED_VERSION`: confirm whether the store was written by a newer ChromaticHub schema version; do not downgrade or strip unknown fields without explicit migration approval.
     - For `INVALID_SCHEMA`, `BYTE_LIMIT_EXCEEDED`, symlinks, or non-regular entries: move the offending entry/directory out of `chromaticHub/cards/` into the **separate** private off-store moved-evidence directory only after owner approval (keeping the original backup intact); reconstruct lost identities explicitly via normal API calls after restart if desired.
     - For `ASSOCIATION_CONFLICT`: inspect both conflicting regular `<cardId>/state.json` records (revisions, character entries, timestamps in backup metadata) and obtain an explicit owner decision on which single record is authoritative (or whether one should be moved to the separate moved-evidence directory and/or rebound to its distinct avatar). Never merge identities by name or copied UUID.
  4. Complete Section 4.

## 4. Mandatory Post-Recovery Verification

Before resuming mutations on the recovered user store:

1. Verify `<userRoot>/chromaticHub/` contains only `cards/`, every child of `cards/` is a valid UUID v4 directory (`0700`), and every `<cardId>/` directory contains **only** `state.json` (`0600`, regular file, `nlink == 1`, no symlinks).
2. Parse and validate every regular `state.json` in `<userRoot>/chromaticHub/cards/` (`schemaVersion === 1`, `cardId` matches directory name, no duplicate `avatar` claims across cards, canonical compact JSON, within byte limits).
3. Verify both the untouched original pre-recovery backup and the separate moved-evidence directory remain intact outside `<userRoot>`.
4. Start SillyTavern and perform read-only `resolve` checks against the affected avatars to confirm independent readback matches the verified on-disk `storageRevision`, `registry.revision`, and character entries before issuing any deliberate new mutation.
