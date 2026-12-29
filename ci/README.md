# CI notes

The workflow (`.github/workflows/ci.yml`) runs four jobs (no browser/HTML test dependencies; Desktop GUI tests use PySide6 offscreen):

- **core-and-cli** — full matrix Windows/macOS/Linux × Python 3.11/3.12:
  - Core unittest suite (`python -m unittest discover -s hek-core/tests -t hek-core -v`)
  - CLI smoke (`python -m pip install -e hek-core`, `hek --version`, `hek gates catalog --json`)
  - Desktop tests run only in the `desktop-gui` job to avoid repeating the suite across six extra matrix entries
- **lifecycle-openspec** — Ubuntu/macOS/Windows with Node 22 and `@fission-ai/openspec@1.12.0`:
  - `openspec validate <change> --type change --strict --no-interactive` for active repository changes
  - lifecycle tests (`test_openspec_integration` using the real OpenSpec CLI, `test_lifecycle_service`, `test_requirement`, `test_runtime_security`)
- **desktop-gui** — Ubuntu/macOS/Windows with PySide6 installed:
  - import check of `hek_desktop.app` and `hek_desktop.windows.main_window`
  - offscreen `MainWindow` creation smoke
  - full Desktop offscreen test suite (`python -m unittest discover -s hek-desktop/tests -t hek-desktop -v`)
- **packaging** — Ubuntu 3.12:
  - installs PyInstaller, runs `python scripts/build_release.py --single-file`
  - builds Core/Desktop wheels + single-file `hek` executable + `dist/release-manifest.json` + `dist/SHA256SUMS`
  - validates `--version --json` and `gates catalog --json` envelopes (wheel + single-file) and `sha256sum -c SHA256SUMS`
  - uploads the `dist/` release artifacts
