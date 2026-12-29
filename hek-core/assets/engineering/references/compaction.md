# Long-Round Context Compaction Preservation

Optional practice for long implementation rounds when the host agent supports context compaction. It preserves the current round contract across compaction; it is not part of the OpenSpec lifecycle and never replaces `tasks.md`, HEK gates or evidence.

## Protocol

1. Keep a short round contract (≤ 50 lines) with: current task/change id, workflow profile and phase, key constraints/decisions, in-scope and forbidden paths, pending steps, exact verification command, last verification result and open questions.
2. Before compaction (PreCompact hook or manual checkpoint), snapshot the contract plus the hook payload into a local state directory (e.g. `.claude/compaction-state/`).
3. After compaction (SessionStart matcher `compact` or manual resume), re-read the round contract and latest snapshot before continuing implementation; re-query OpenSpec/HEK state (`hek_workflow_profile`, `hek_requirement_overview`) rather than trusting memory.
4. Never store secrets or personal data in the contract/state files.

Portable templates live in `hek-core/assets/templates/compaction/` (`round-contract.md.tmpl`, `save-state.sh.tmpl`, `settings-hooks.json.tmpl`, `README.md`). They are opt-in developer tooling; HEK does not install them automatically and they must not be copied into `.hek/kit/**`.
