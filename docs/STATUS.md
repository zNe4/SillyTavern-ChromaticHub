# ChromaticHub — status

As of 2026-12-03, published `main` is `6af0aadb5860d0fb9d1f1b5e6ba5583dd3f3dc86`. This page records evidence. Production writes, G6 native preparation and execution, and publication require separate owner authorization.

## Milestones

| Milestone | Disposition |
| --- | --- |
| H00 / ADR-001 / H01-A | The owner reported P0–P3-D and post-restart P4 browser acceptance of card-scoped metadata through character operations, rename, copy, import/export and restart. ADR-001 records card-local ownership and H01-A documents the proposed identity and locator contract. Original offline PNG/storage and checkout receipts remain incomplete. Durable installed-card locator and native-write questions remain open. |
| H01-B0 / H01-B1 | The pure versioned registry and full-card SillyTavern read-only adapter are integrated. H01-B0 performs no SillyTavern network access. H01-B1 performs no persistent writes. |
| H01-B2 / H01-B2-F1 and H01-B3-B | The guarded card mutation controller with bounded preliminary reads and the editor-safety evaluator and adapter were accepted for synthetic testing only. The runtime editor-safety adapter remains unconditionally deny-only. Native editor-save safety and card mutation remain unqualified. The H01-B3-B implementation reported 342/342 synthetic tests at `e3e489a4f2444b98e031021b5f0246372ac5e644`. |
| H01-B3-D2 C0/C1/C2 | Pure sidecar state, guarded filesystem store and per-user transaction controller were integrated at `e9a22c4bcd6166b170e58fb238c2fd8eb95c59e1`, `45370e9387a791146052255f871134dc5f3b5dcd` and `0796a0030be90f81430534a1dae50e5e9bb7e0d2`. Native persistence remains unqualified. |
| H01-B3-D2-D / G5 | The HTTP server plugin was integrated and tested at `7c70b56ae4e6990572bf85ccb58756482ba2181b`. Published main records owner acceptance for disposable native read-only integration only. G5 tested disabled-by-default HTTP, opt-in reads, write denial, authentication, CSRF, no-store responses, fixture integrity and shutdown within the recorded scope. See the [G5 acceptance record](acceptance/H01-B3-D2-D-G5-native-read-only-acceptance.md) for the exact limits. |
| G6 | O-B1-R3 was rejected. O-B1-R4 remains suspended. The archive remains an unaccepted candidate as a whole. O-A-R4 component-level technical acceptance is a reported prior decision. G6-R0 review required correction. G6-R1 is pending independent review and native proof. G6-W needs separate design and owner authorization. |

The H01-B3-B test count is historical implementation evidence. The earlier status recorded independent review of the four-file candidate, targeted safety checks and verification of the owner-integrated commit.

The [server entry point](../index.mjs) remains HTTP opt-in and hardcodes `writeEnabled = false`. Its SHA-256 remains `605c596fa191a382d8ae4e59608319183bd115df3c2536942830d054d6e7c908`, the G5 pin. G5 covered the checked sidecar paths and disposable PNG fixtures. Production activation, native persistence and populated cross-user isolation remain outside that evidence.

## Recovery and current engineering focus

- CH-REC-A-R independently passed for preservation and documentation and was accepted locally at `a01` commit `70d2f85e8f828bef837f1b67815fa3e71a8c443e`, tree `eeab688caf27ef5330aa92630d48477f1825ee3b`.
- Local `archive/g6-o-b1-r3` preserves exactly the 15 O-B1-R3 files from the recovery ZIP at commit `6357ef9e49c4db0012082c443ccc7b2bf19594cd`, tree `c4187597325945a4b3a527727890cfac9f6eb1fb`. Its parent is published main. Keep the archive local with its historical branch, HEAD and untracked-file admission checks intact.
- Recovery retained `ChromaticHub-recovery-20261203-173121.zip` with SHA-256 `5c39ae651809cfea65bde33bdff43fe1a32611dd29cfec86a5f44ab8e93f1e5f` and untracked `.patch.txt`. Independent review reported that the patch and all 15 archived files matched the ZIP byte for byte. The owner reported that the original G5 temporary directory is gone. The G5 acceptance record remains in force and the historical native receipts were outside the recovery review.
- R3-Q1 and R3-Q2 remain findings under the archived contract. R3-Q1 found that caller-supplied observations could produce positive preparation evidence. R3-Q2 found missing fixture type consistency checks and combined observations from different filesystem reads. A preparation receipt records evidence and never itself conferred authority to launch or enable writes.
- The owner ratified the trusted-host, isolated-workload model. The G6 replacement uses a read-only Bubblewrap profile and pinned, staged source. The original G6 specification and historical records are incomplete, and any additional recovered guarantees must be reconciled. See the [G6 isolation decision](design/G6-isolation.md) and [owner-native runbook](../tests/native/g6/README.md).
- Independent review of G6-R0 at `649ffb91f945e5ea389472e6eba548aac824525f`, tree `859f20d4db06faa4f420c093ba1574e2eaf8e9d5`, returned **CORRECTION REQUIRED**. ChatGPT substantiated G6-R0-B1 (receive-only host bind propagation) and G6-R0-B2 (Bubblewrap-supplied `PWD`). G6-R1 implements both corrections and awaits incremental independent review of the exact candidate. Preparation and native proof require subsequent owner authorizations. Other native qualification items and optional observations remain pending.

## Outstanding acceptance and safety limits

- Native sidecar persistence, restart and independent readback, error and uncertainty handling and recovery, populated multi-user isolation, approved concurrency guarantees and safe production activation remain open. Preserve per-user scope, locator and path restrictions, authentication and CSRF, card PNG integrity, fail-closed behavior and quarantine.
- The earlier H01-B3-C card-editor questions remain open. Pending, debounced or in-flight saves and stale hidden `#character_json_data` can overwrite independent changes. `getOneCharacter()` alone does not synchronize the hidden editor field. Editor closure or DOM checks alone cannot certify quiescence. Native HTTP success alone cannot certify the backing PNG write. Card writes require verified editor safety and independent persisted readback.
- Any future card-editor native qualification still needs an approved disposable protocol with an isolated data root, distinct server port and browser profile, verified runtime and read-only preflight, and explicit backup, rollback and stop criteria. Account for cross-tab writers, changes in avatar locators and unknown post-dispatch outcomes.
- Android/Termux, actual native editor races, concurrent tabs, group writes and rename safety remain unproven. Card UUIDs are local to each installed card, avatar filenames are mutable locators, and SillyTavern `characterId` values are ephemeral indexes. ChromaticDialogue speaker codes and chat-local NPCs stay chat-local, and ChromaticImages and ChromaticMessages retain their respective ownership.
- The card merge route has no server-side compare-and-swap. Per-card queues cannot guarantee cross-tab atomicity. Fail closed on unknown or ambiguous state and quarantine unresolved writes without automatically retrying an ambiguous POST. No user-card writes, group writes, chat writes, or production activation are authorized here.

Use the [engineering workflow](WORKFLOW.md) and [repository instructions](../AGENTS.md). The [Antigravity guide](process/ANTIGRAVITY-WORKFLOW.md) and [OpenCode guide](process/OPENCODE-WORKFLOW.md) are superseded historical records.

See the [ADR-001 decision](decisions/ADR-001-card-scoped-identity.md), [H00 research](research/H00-source-investigation.md), [H00 acceptance record](acceptance/H00-C-card-registry-acceptance.md) and [H01-A identity contract](design/H01-A-identity-contract-v0.1.md).
