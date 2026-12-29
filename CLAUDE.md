# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

# HEK v2 — Development Rules

## Version bump (mandatory, dual-version)

HEK v2 uses two independent `2.0.X` versions: **Core** (`hek-core`, also `KIT_VERSION`) and **Desktop** (`hek-desktop`). They do not need to match. Bump only the package(s) whose code changed:

```bash
# hek-core only (core __version__, KIT_VERSION, core pyproject; updates desktop's hek-core>= floor)
python scripts/bump_version.py --core

# hek-desktop only (desktop __version__ and pyproject; leaves hek-core untouched)
python scripts/bump_version.py --desktop

# both packages, each advancing from its own current patch
python scripts/bump_version.py --all

# inspect / explicit values
python scripts/bump_version.py --show
python scripts/bump_version.py --set-core 2.0.X
python scripts/bump_version.py --set-desktop 2.0.X
```

Rules:
- A Desktop-only update MUST NOT bump `hek-core`; use `--desktop`.
- A Core change bumps Core with `--core`; `hek-desktop` keeps its own version, while its `hek-core>=...` minimum floor is synchronized to the new Core version.
- Each package stays internally consistent: Core locations (`__version__`, `KIT_VERSION`, `hek-core/pyproject.toml`) match; Desktop locations (`__version__`, `hek-desktop/pyproject.toml`) match and its `hek-core>=...` floor is `<=` the repo Core version.
- `hek-core/tests/unit/test_versioning.py` enforces the `2.0.X` format and per-package consistency. Do not force Core and Desktop to the same version.

## Commands

```bash
# Install (editable); Core uses pydantic + claude-agent-sdk, Desktop adds PySide6-Essentials, pyte, pywinpty (win32)
python -m pip install -e hek-core
python -m pip install -e hek-core -e hek-desktop

# Tests from repo root (each tests/ package adds its own src to sys.path; no install needed)
python -m unittest discover -s hek-core/tests -t hek-core -v
python -m unittest discover -s hek-desktop/tests -t hek-desktop -v

# Single test file / class / case
python -m unittest hek-core/tests/unit/test_versioning.py
python -m unittest hek-core/tests/unit/test_versioning.py -k ReleaseVersionTests
(cd hek-core && python -m unittest tests.unit.test_versioning.VersioningTests.test_classify_versions)
(cd hek-desktop && python -m unittest tests.test_gui_offscreen -k test_pages_define_only_page_classes)

# CLI smoke / typical usage
hek --version
hek environment
hek project inspect --path .
hek check --path .
hek gates catalog --group backend --stack java
hek api --stdio

# Launch Desktop GUI
hek-desktop
```

Desktop GUI tests are offscreen (`QT_QPA_PLATFORM=offscreen` is set by `hek-desktop/tests/test_gui_offscreen.py`) and are skipped when PySide6 is not installed. CI (`.github/workflows/ci.yml`) runs core tests on ubuntu/3.11, macos/3.12, windows/3.12 plus CLI smoke, and a separate desktop-gui job (3.12, all OSes) that installs PySide6 deps and checks module import + offscreen `MainWindow` creation.

## Architecture

Two independent Python packages, both `requires-python >= 3.11`:

- **`hek-core`** (distribution `hek-core`, script `hek`) — runtime dependencies: `pydantic` (typed agent runtime events/requests), `claude-agent-sdk` (Claude Code structured driver) and the external `acpx` runtime (`npm install -g acpx`) for the ACP driver (Gemini CLI/OpenCode) via `assets/agent_runtime/acpx_bridge.mjs`; no bundled Node runtime. Layers under `hek-core/src/hek_core/`:
  - `kernel/` — pure domain primitives: path containment/symlink safety, git facts, SemVer/fingerprints, diagnostics, Plan/Apply/Receipt with `plan_id` snapshot binding and operation locks, backups, plan store, dependency-free YAML subset parser, redaction.
  - `contracts/` — versioned JSON Schemas (`contracts/schemas/*.json`, e.g. `plan.v1`, `receipt.v1`, `identity.v2`, `api-envelope.v1`, `diagnostic.v1`) with a dependency-free validator (`validate.py`) and unified diagnostics catalog (`contracts/diagnostics.yaml`). Schemas are package data in `hek-core/pyproject.toml` — add new `.json` files there if packaging changes.
  - `adapters/` — environment probing, OpenSpec Node CLI adapter, agent registry (single data table), JSON storage, asset manifest.
  - `engine/` — feature engines: `onboarding/` (inspect/detect/plan/apply/check, agent state machine, guide, Core-hosted engineering Skill), `repair/` (repair + uninstall + upgrade plans), `gates/` (catalog/config/runner/service), `federation/` (workspace membership, board, briefs, session guard), `migration/`, `lifecycle/`, `gitops.py`, `oplog.py`.
  - `api/` — JSON-RPC 2.0 over stdio (`api/server.py`, `api --stdio`), uniform response envelope from `api/envelope.py` (`api-envelope.v1`).
  - `cli/` — `hek` argparse CLI; shares the same engines and envelope as the API. Fail-closed exit code `2`.
- **`hek-desktop`** (distribution `hek-desktop`, script `hek-desktop`) — PySide6/Qt (Material 3) GUI for Windows/macOS. Services (`services/`, Qt-free) call `hek_core` directly via lazy in-process imports and use the `hek` CLI via subprocess for environment probing. UI layering: `theme/` → `ui/` → `components/` → `pages/` → `windows/`. Page files may only define their `Page` subclass (enforced by `test_pages_define_only_page_classes`); components expose intent signals and never navigate/call services; no hardcoded user-facing strings (English default + 简体中文 via i18n, `retranslate()`); async work uses `async_task.submit` + monotonic sequence tokens. Workspace store: `~/.hek-desktop/v2/workspaces.json`. Full rules: `docs/desktop-v2-ui.md`.

### Transaction model

All writes go through `Plan → Confirm → Apply → Receipt` with `plan_id` snapshot binding, pre-apply backups stored outside the repo, rollback on failure, and operation locks (`kernel/operation.py`, `kernel/apply.py`, `kernel/plan_store.py`, `kernel/backup.py`). Plans/receipts are validated against the versioned contracts. Onboarding, upgrade, reinstall, repair, uninstall, gates config, migration, and workspace membership changes all follow this path.

### Assets, project state and global dirs

- `hek-core/assets/` (templates, gate catalog/presets, engineering Skill, onboarding guide template, migrations, manifest) is resolved via `config.assets_root()` (override `HEK_ASSETS_ROOT`) and served from the Core install path (`kit_storage: core`); never copy `.hek/kit/**` into a project. The `engineering` Skill is Core-hosted only and served via the HEK MCP server (`hek://skill/engineering` resource tree + `hek_skill_read` tool); it is never written into project Skill roots (`.claude/skills/engineering`, ...) or the global HEK dir.
- Global HEK dir defaults to `~/.hek-desktop` (override `HEK_GLOBAL_DIR`). Core materializes the onboarding guide (`guides/agent-onboarding.md`) there on Desktop startup, `onboarding.handoff`, and agent onboarding state MCP tool calls, and removes any legacy `skills/engineering/` copy.
- Per-project state lives under `.hek/`: `VERSION`, `state/kit-identity.json`, `state/onboarding.json`, `state/agent-onboarding.json`. Project facts (`agent-policy.yaml`, `profile.yaml`, `identity.yaml`, `ai.json`, `gates.yaml`) are never silently overwritten.
- Agent onboarding state machine: `.hek/state/agent-onboarding.json` driven by the HEK MCP tools `hek_onboarding_state_begin|show|set` (the `hek onboarding-state` CLI was removed); `pending → inspecting → configuring → verifying → ready` with `blocked`/`failed` branches; `state: ready` re-runs the project check and refuses to write unless it passes. Desktop wizard polls this file during integration.

### Non-negotiable boundaries

- Initialization is **Desktop GUI only**: no public `hek init` / headless init command or API.
- HEK itself has **no Node commands** (`hek` is Python). OpenSpec keeps its Node CLI (Node ≥ 20.19, OpenSpec 1.12), detected by the GUI and controlled by Python Core.
- Workspace federation: main repo coordinator + single workspace Agent launched from primary repo + per-repo local SDD + GUI board; the same project may join multiple workspaces.
- Agent-facing docs/prompts must instruct agents to use only the HEK v2 MCP server (`hek mcp` tools/resources) and ignore legacy Node `hek 1.0.0`; onboarding/upgrade/reinstall/repair install the HEK MCP configuration for the selected agent (`agent-mcp` check).

### Design references

- `docs/refactor-baseline.zh.md` — design authority for P0/P1 decisions and prototype interactions.
- `docs/desktop-v2-ui.md` — Desktop V2 layering and componentization rules.
- `openspec/config.yaml` — OpenSpec config (`harness-engineering` schema, all artifacts in zh); OpenSpec owns the change lifecycle/artifacts/`tasks.md`, HEK governance is a sidecar.
