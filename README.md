# SillyTavern-ChromaticHub

**ChromaticHub** is a card-scoped character identity registry and minimal identity API for SillyTavern. A narrator, simulator, or ordinary character card may define multiple individually addressable characters, even when they share the same display name.

**Status.** G5 owner-native acceptance covers disposable read-only HTTP integration only. HTTP is opt-in and the server plugin hardcodes native writes disabled. G6 remains suspended. See [project status](docs/STATUS.md) and the [G5 acceptance record](docs/acceptance/H01-B3-D2-D-G5-native-read-only-acceptance.md).

## Core idea

- **Card-persistent:** a reusable registry in Character Card V2/V3 extension metadata, proposed namespace **data.extensions.chromaticHub**.
- **Card-local identity:** a character's local ID is meaningful only together with its installed owning card; duplicated or imported cards may copy IDs yet remain independent.
- **Chat-local:** provisional NPCs and ChromaticDialogue speaker codes such as **c1** belong to the chat, not the reusable card identity registry.
- **Other extensions retain ownership:** ChromaticImages owns trusted image assets and generation permissions; ChromaticMessages will own message history and explicitly declared story continuation.
- **No global person database or name-based identity merging** in the initial scope.

## Documentation

- [ADR-001: Card-scoped character identity](docs/decisions/ADR-001-card-scoped-identity.md) — accepted direction and implementation constraints.
- [H00 source investigation](docs/research/H00-source-investigation.md) — pinned SillyTavern source findings; older global-registry exploration and why it was superseded.
- [H00-C native acceptance record](docs/acceptance/H00-C-card-registry-acceptance.md) — test sequence, exact fingerprints, evidence level and outstanding receipts.
- [H01-A identity contract](docs/design/H01-A-identity-contract-v0.1.md) — installed-card ownership, validation, and persistence constraints.

## Coding-agent workflow

- [Root AGENTS.md](AGENTS.md) gives the repository instructions.
- [Engineering workflow](docs/WORKFLOW.md) defines assignment scope, local Git work, independent review and owner acceptance.

The H00 tests used an isolated localhost SillyTavern instance with disposable cards and **no provider generation**. Do not use the research probe namespace in production.
