# Runtime

Runtime packaging specification for HEK v2:

- **Python**: 3.11+ (Core uses `pydantic`, `claude-agent-sdk`; Desktop adds `PySide6-Essentials>=6.7`, `pyte>=0.8`, `pywinpty>=2.0` on Windows).
- **Bundled assets**: `hek-core/assets` (templates, gate catalog/presets, migrations, guides, engineering Skill, OpenSpec schema/platform skills) are copied into `hek_core/assets` inside the wheel and PyInstaller bundles. Projects never receive `.hek/kit/**` copies; assets resolve from the Core install path via `config.assets_root()`.
- **External prerequisites**: Node.js >= 20.19 and OpenSpec 1.12 are detected by the GUI and controlled by Python Core. ACP agents (Gemini CLI/OpenCode) also require the `acpx` runtime (`npm install -g acpx`). HEK ships no `node`/`npm`/`npx` commands and does not bundle them.
- **Version / protocol / fingerprint**: every artifact reports `core_version`, `kit_version`, `api_schema_version`, `protocol` (`jsonrpc-2.0`) and `source_fingerprint` via `hek --version --json`; `release-manifest.json` records the same values with artifact hashes and `SHA256SUMS` covers every artifact.
- **Build**: `python scripts/build_release.py --single-file` builds offline wheels (Core + Desktop), the single-file CLI (PyInstaller), the release manifest and checksums; container recipe: `hek-core/packaging/cli/Dockerfile`.
