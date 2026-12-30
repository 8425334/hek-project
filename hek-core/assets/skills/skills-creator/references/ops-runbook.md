# Operations troubleshooting Skill runbook

Use this guide when the user describes test/production servers, test/production databases, logs or services.

Suggested structure:
1. Clarify environments (`test`, `prod`) and what is forbidden in production (no data writes, no DDL/DML, no service restart/kill, no full-table scans, no unbounded logs).
2. Prefer prompt-only triage steps first: what evidence to collect, what not to do, when to escalate.
3. If scripts are needed, use bounded fixed checks instead of arbitrary SQL/shell:
   - `args_schema` uses enums such as `env: [test, prod]` and `check: [slow_queries, connections, locks, table_sizes]`
   - script maps check ids to fixed read-only queries with `LIMIT`, statement timeout and read-only transaction/account
   - log inspection uses bounded tail/line/time-range parameters, never full-disk scraping
4. Add `safety.yaml` with test/prod policies and per-environment credential variable names (for example `OPS_TEST_DB_DSN`, `OPS_PROD_DB_DSN`).
5. Document in SKILL.md and `references/prod-runbook.md` that production is read-only and requires confirmation; report evidence and suggested next steps instead of modifying production automatically.

Example production checks: service health summary, connection count, top slow queries via read-only replica, lock wait summary, bounded recent error logs. Avoid `kill`, `restart`, `UPDATE`, `DELETE`, `TRUNCATE`, `DROP`, arbitrary SQL text from the Agent, and unbounded scans.
