# Safety policy guide

For any Skill that can touch test or production systems, add `safety.yaml` (`skill-safety.v1`).

Minimum production requirements:
- `level: production`
- `read_only: true`
- `requires_approval: true`
- `forbidden_operations` must cover DDL/DML/write operations (`insert`, `update`, `delete`, `drop`, `alter`, `truncate`, `write`), `restart`/`kill`, and `shell`/`shell_write`
- `allowed_operations` lists only bounded read/diagnostic operations (`select`, `explain`, `show_status`, `read_logs`, ...)
- `limits` must declare bounded `timeout_seconds`, `max_rows`, `max_time_range_minutes`, `max_output_chars`, `max_concurrency`
- `target_requirements` should include `read_only_credentials`

Environment bindings:
- `actions[]` lists allowed environments; production actions must declare `risk: read` and `requires_approval` where needed.
- `scripts[]` lists allowed environments and per-environment `env_required` names; never inject test credentials in production or vice versa.

Static safety:
- Production-bound scripts are statically scanned for write SQL/DDL/DML, restart/kill, destructive shell/delete, and undeclared process execution.
- Production arguments must be bounded enums or fixed check ids; do not accept arbitrary SQL or shell strings.
- Scripts must still use read-only database credentials and enforce `LIMIT`, statement timeout and connection timeout at runtime.

The policy is a declaration; Core runner enforces environment selection, read-only/write rejection, approval, env isolation, timeout/output limits, redaction and audit. It is not an OS sandbox.
