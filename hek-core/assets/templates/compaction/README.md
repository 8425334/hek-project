# Token Compaction Preservation Templates

Portable templates that preserve the current round contract across host-agent
auto-compaction. They are optional developer tooling; HEK never installs them
automatically and they do not replace HEK or OpenSpec state.

## Files

- `round-contract.md.tmpl` — current round contract, kept ≤ 50 lines
  (task, contract fields, file scope, pending items).
- `save-state.sh.tmpl` — PreCompact hook that snapshots the round contract and
  hook payload into a local state directory.
- `settings-hooks.json.tmpl` — Claude Code `PreCompact` + `SessionStart`
  (matcher `compact`) hook snippet that re-injects the contract after
  compaction.

## Usage

1. Copy `round-contract.md.tmpl` to `.claude/round-contract.md` and
   `save-state.sh.tmpl` to `.claude/hooks/save-state.sh` (make it executable).
2. Merge the `hooks` snippet from `settings-hooks.json.tmpl` into your local
   agent settings; keep any existing hooks.
3. Before each implementation round, update `.claude/round-contract.md`.
4. After compaction, re-read `.claude/round-contract.md` (and the latest
   snapshot under `.claude/compaction-state/`) before continuing.

For agents without native compaction hooks, run `save-state.sh` manually
before a long round or when compaction is expected and re-read the contract
afterwards. Keep secrets and personal data out of the contract/state files.
