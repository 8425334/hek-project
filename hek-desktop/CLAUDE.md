# HEK Development Rules

When modifying `hek-desktop`, bump only the Desktop patch version `2.0.X` before finishing:

```bash
cd .. && python scripts/bump_version.py --desktop
```

This updates `hek_desktop.__version__` and `hek-desktop/pyproject.toml` only; it must not bump `hek-core`. Core and Desktop use independent dual versions; see the workspace `../CLAUDE.md`.
