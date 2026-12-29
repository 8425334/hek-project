# Context Update Decisions

Root `.hek/context/ai.json` is a compact routing index, never a second policy file. It contains only the project summary, module paths, short module summaries, `read_when` keywords, referenced `AI.md` paths, and canonical entrypoints. Keep it compact (HEK v2 budget: 8192 bytes). Indexed `AI.md` files contain detailed local responsibilities, boundaries, invariants, dependencies, entrypoints, contracts, and verification guidance. They remain supplemental to native instructions and `.hek/project/agent-policy.yaml`.

For every non-trivial change decide and record context impact before apply:

- Update `ai.json` for `project-summary`, `module-topology`, `context-route`, or `entrypoint` changes.
- Update affected `AI.md` files for `responsibility`, `boundary`, `invariant`, `dependency`, `contract`, or `local-verification` changes.
- Use `none` only when neither layer changes, and explain both decisions.
- Ensure every planned deliverable file is accounted for in review evidence; review changed files must match what was actually changed.

HEK v2 does not copy context helper scripts into the project: perform these updates directly in the project's context files and let the `hek_project_check` MCP tool validate the installed kit/state. Do not create `.hek/kit/**` or edit protected kit files.

## Deterministic context resolution

Core provides `hek_core.engine.context.resolve_context(root, targets, keywords)`: it loads `.hek/context/ai.json` (schema_version 1, `entries` list; optional `modules` with `path`, `context`, `summary`, `read_when` 1–8 keywords and a mandatory root module `path: "."`), validates relative paths, selects declared entries plus modules matching target path ancestors or `read_when` keywords in parent→child order, and enforces `budget.max_input_bytes` (default 262144). `context_fingerprint` hashes the ordered file bytes for stable-prefix caching; `record_cache_event`/`cache_stats` track hit/miss/bypass (bypass excluded from hit-rate denominator; target ≥ 0.995).

## Context impact declaration

When a change has `openspec/changes/<id>/context-impact.json`, `common.context-docs` validates it: `analyzed_paths` (relative non-empty), `signals`, and `ai_json`/`ai_md` declarations with `required`, `paths` and `reason`. Signals `project-summary|module-topology|context-route|entrypoint` require `ai_json.required=true` with existing target paths; `responsibility|boundary|invariant|dependency|contract|local-verification` require `ai_md.required=true`; `none` must be the only signal. Use `Not applicable`-style reasons when a layer is genuinely unaffected.
