# Skill pack format

A Skill pack is a bounded UTF-8 text directory:

```text
my-skill/
├── manifest.yaml
├── SKILL.md
├── safety.yaml            # optional but required for test/prod operations policies
├── references/*.md
└── scripts/*.py           # optional, Python only
```

Rules:
- `manifest.yaml` follows `skill-pack.v1`: `schema_version: 1`, lowercase name, SemVer version, description, entry `SKILL.md`, optional `scripts` and `actions`.
- `SKILL.md` must start with YAML frontmatter declaring the same `name` and a `description`.
- Allowed extensions: `.md`, `.yaml`, `.yml`, `.json`, `.txt`, `.py`; no symlinks, binaries, `.env*`, `secrets/`, path traversal or absolute paths.
- Limits: at most 200 files, 512 KiB per file, 2 MiB total. Names are reserved for built-ins (`engineering`, `workspace-actions`, `skills-creator`) and `openspec-*`.
- Actions may only use `kind: prompt`; action ids are unique per pack; prompts support `{input}`, `{project}`, `{project_name}`, `{root}`, `{workspace}`, `{language}`.
- Scripts declare `id`, `path: scripts/<name>.py`, `runtime: python`, argument schema, `timeout_seconds`, `risk: read|write`, and `env_required` names only.

See `docs/skill-packs.md` for full field definitions and script execution protocol.
