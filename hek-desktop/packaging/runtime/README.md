# Desktop runtime packaging

## Runtime contents

- Python 3.11+ (stdlib only Core + `hek_core/assets` bundled inside the package; `contracts/` schemas and `diagnostics.yaml` are package data).
- Desktop dependencies from `hek-desktop/pyproject.toml`: `PySide6-Essentials>=6.7`, `markdown>=3.5` (Markdown rendering for the workbench document reader), `hek-core` (same version as Desktop). Structured agent turns run through Core's `claude-agent-sdk` / embedded `acpx` runtime drivers; raw output is rendered by the built-in read-only output viewer.
- HEK Core assets (`hek-core/assets`) are copied into `hek_core/assets` inside the wheel / PyInstaller bundle; `config.assets_root()` resolves the package-local copy first, then the source checkout, and honours `HEK_ASSETS_ROOT` only as an explicit trusted override.
- Node.js >= 20.19 and OpenSpec 1.12 are **external prerequisites** detected by the GUI and controlled by Python Core; the bundle does not ship `node`/`npm`/`npx` shims.

## Build artifacts

`python scripts/build_release.py` (offline, stdlib-only builder) produces in `dist/`:

| Artifact | Contents | Verification |
|---|---|---|
| `hek_core-<version>-py3-none-any.whl` | Core package + `hek_core/assets` + `hek_core/contracts` | extracted into a clean directory, `--version --json` and `gates catalog --json` envelopes validated against `api-envelope.v1` |
| `hek_desktop-<version>-py3-none-any.whl` | Desktop package + fonts/icons assets | installed in the desktop-gui job with PySide6 and smoke-imported |
| `single/hek(.exe)` (`--single-file`) | PyInstaller one-file CLI (Core + assets + contracts) | executed from a temp directory: `--version --json` and `gates catalog --json` envelopes validated |
| `release-manifest.json` | versions, `source_fingerprint`, artifact sha256/size, verification results | compare `source_fingerprint` with `hek --version --json` |
| `SHA256SUMS` | sha256 for every artifact + manifest | verify before distribution/installation |

`python scripts/build_release.py --single-file` is the CI packaging smoke command (see `.github/workflows/ci.yml` job `packaging`).

## Application icon

- Master artwork: `hek-desktop/src/hek_desktop/assets/icons/hek.svg` (rounded-square H monogram with a mint governance-node bridge).
- Generated assets under `hek-desktop/src/hek_desktop/assets/icons/app/` (committed so CI/packaging need no rasterizer): PNG sizes 16/24/32/48/64/128/256/512/1024, multi-size `hek.ico` (16–256) for Windows, `hek.icns` for macOS.
- Regenerate after editing the SVG: `QT_QPA_PLATFORM=offscreen python scripts/build_app_icon.py` (needs PySide6 + Pillow).
- Runtime: `theme.app_icon()` returns a multi-resolution `QIcon` (PNGs 16–256) applied to `QApplication` and `MainWindow`; packaging passes `--icon .../hek.ico` (Windows) or `--icon .../hek.icns` (macOS).

## Version / protocol / fingerprint query

```bash
hek --version --json
# data: core_version, kit_version, api_schema_version, protocol (jsonrpc-2.0), source_fingerprint
hek environment --json
cat dist/release-manifest.json   # artifact hashes + desktop_version + source_fingerprint
```

## Managed source / supply-chain checks

- All release inputs come from the repository checkout; the builder does not download assets or dependencies.
- `source_fingerprint` is the SHA-256 manifest fingerprint of the bundled `hek-core/assets` tree (`kernel.versioning.source_fingerprint`); wheel and single-file verification require the running artifact to report the same fingerprint (`--version --json`).
- `SHA256SUMS` and `release-manifest.json` are the reference hashes for artifact distribution; verify them in CI or before unpacking an installer.
- `HEK_ASSETS_ROOT` is an explicit trusted override for advanced/portable installs; never point it at an untrusted directory.
