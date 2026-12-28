# HEK Development Rules

When modifying `hek-core`, bump only the Core patch version `2.0.X` before finishing:

```bash
cd .. && python scripts/bump_version.py --core
```

This updates Core `__version__`, `KIT_VERSION`, `hek-core/pyproject.toml`, and the `hek-core>=...` floor in `hek-desktop/pyproject.toml`. It does not bump the `hek-desktop` version. Core and Desktop use independent dual versions; see the workspace `../CLAUDE.md`.
