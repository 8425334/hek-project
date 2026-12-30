# Creator examples

## Test/production database troubleshooting

- Name: `ops-db-troubleshoot`
- Environments: `test`, `prod`
- Actions: `triage_database` (read-only), `inspect_logs` (read-only), `compare_environments` (read-only)
- Scripts: `query_db_checks.py` with arguments `{env: enum(test, prod), check: enum(slow_queries, connections, locks), window_minutes: integer 1..15}`
- `safety.yaml`: production read_only + requires_approval + limits (`timeout_seconds: 15`, `max_rows: 100`, `max_time_range_minutes: 15`, `max_output_chars: 16000`, `max_concurrency: 1`), forbidden DDL/DML/restart/kill/shell, env vars `OPS_TEST_DB_DSN` and `OPS_PROD_DB_DSN` bound separately.

## Prompt-only checklist Skill

- Name: `release-readiness`
- No scripts; `SKILL.md` + `references/checklist.md`
- Actions: `pre_release_check` with prompt asking the Agent to inspect project facts and report gaps.

## Anti-patterns

- Arbitrary SQL string in production arguments.
- `shell=True`, `os.system`, restart/kill scripts, full log dumps, missing `safety.yaml`, or credentials written into SKILL.md/manifest/scripts.
