# Script guide

Scripts are optional; prefer prompt-only or fixed diagnostic checks.

Script requirements:
- Only `runtime: python` is supported.
- Entry receives one argument: path to a temporary JSON file containing the validated arguments object (read with `json.loads`). Do not read credentials or pack files from unexpected locations.
- Read credentials from environment variables declared in `env_required`; never print or persist values.
- Write output to stdout (JSON preferred), errors to stderr, and exit 0 on success.
- Honor `timeout_seconds`; keep scripts short and bounded.
- Production-bound scripts must be read-only (`risk: read`), map enum/fixed check ids to bounded read-only operations, use `LIMIT`/timeouts/read-only connections, and never execute shell commands, restart/kill processes, or run DDL/DML.
- `risk: write` scripts require Desktop confirmation and are rejected in `read_only` environments.
- Do not execute scripts during creation; Core validates them statically and Desktop installs them for later approved execution.
