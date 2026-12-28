# HEK Development Rules

Every code modification by an agent must bump the patch version `2.0.X` before finishing:

```bash
cd .. && python scripts/bump_version.py
```

Keep `hek-core` and `hek-desktop` versions synchronized; see the workspace `../CLAUDE.md`.
