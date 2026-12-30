"""HEK v2 Python CLI entry point.

Initialization and migration are Desktop-GUI-only and intentionally have no
CLI command. Non-initialization commands share the same Core engines and
envelope as the JSON-RPC API.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .. import API_SCHEMA_VERSION, KIT_VERSION, __version__
from ..adapters.environment import probe_environment
from ..api.envelope import error as envelope_error
from ..api.envelope import ok as envelope_ok
from ..config import assets_root
from ..engine import gitops, oplog
from ..engine.federation import service as federation
from ..engine.federation.board import board, board_run_gates
from ..engine.federation.session import build_session, guard_path
from ..engine.gates import service as gate_service
from ..engine.onboarding import inspect_project
from ..engine.onboarding.preset import PresetError, export_preset, prefill_from_preset, validate_preset
from ..engine.onboarding.service import check_project, detect as onboarding_detect
from ..engine.repair import service as repair_service
from ..engine.repair.uninstall import apply_uninstall, plan_uninstall
from ..kernel.backup import list_backups
from ..kernel.timefmt import format_display_time
from ..kernel.versioning import source_fingerprint
from ..kernel.yaml import YamlError, parse_yaml
from ..api.server import _blocked, _envelope


def _configure_stdout() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass


def _emit(payload: dict[str, Any], as_json: bool, lines: list[str] | None = None) -> None:
    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return
    for line in lines or [payload.get("status", "")]:
        if line:
            print(line)


def _exit_code(payload: dict[str, Any]) -> int:
    code = payload.get("exit_code")
    return int(code) if isinstance(code, int) else (2 if payload.get("status") in ("blocked", "error", "plan-changed", "conflict") else 0)


def _path(args: argparse.Namespace) -> str:
    return getattr(args, "path", None) or getattr(args, "project_root", None) or "."


def _diagnostics_lines(data: Any) -> list[str]:
    lines: list[str] = []
    if isinstance(data, dict):
        for item in data.get("diagnostics") or []:
            if isinstance(item, dict):
                lines.append(f"- [{item.get('level', 'info')}] {item.get('code', '')}: {item.get('message', '')}")
        for item in data.get("errors") or []:
            if isinstance(item, str):
                lines.append(f"- error: {item}")
    return lines


def cmd_version(args: argparse.Namespace) -> int:
    if getattr(args, "version_json", False) or getattr(args, "json", False):
        data = {
            "core_version": __version__,
            "kit_version": KIT_VERSION,
            "api_schema_version": API_SCHEMA_VERSION,
            "protocol": "jsonrpc-2.0",
            "source_fingerprint": source_fingerprint(assets_root()),
        }
        _emit(envelope_ok("app.version", data), True)
        return 0
    print(__version__)
    return 0


def cmd_environment(args: argparse.Namespace) -> int:
    data = probe_environment()
    payload = envelope_ok("environment.probe", data)
    if args.json:
        _emit(payload, True)
    else:
        print(f"Core {__version__}")
        for name in ("python", "git", "node", "openspec"):
            item = data[name]
            status = "ok" if item.get("ok", item.get("available")) else "missing/unsupported"
            print(f"- {name}: {item.get('version') or item.get('path') or '-'} ({status})")
    return 0


def cmd_project_inspect(args: argparse.Namespace) -> int:
    inspection = inspect_project(args.path)
    data = inspection.to_dict()
    if inspection.blocked:
        payload = envelope_error(
            "project.inspect",
            [d.message for d in inspection.diagnostics if d.level == "blocked"],
            error_code=inspection.diagnostics[0].code if inspection.diagnostics else "project.blocked",
            status="blocked",
            data=data,
        )
        code = 2
    else:
        payload = envelope_ok("project.inspect", data)
        code = 0
    if args.json:
        _emit(payload, True)
    else:
        print(f"Project: {inspection.project_root}")
        print(f"Status: {inspection.status} | version: {inspection.installed_version or '-'} -> {inspection.kit_version} ({inspection.version_relation})")
        if inspection.recommended_actions:
            print("Recommended: " + ", ".join(inspection.recommended_actions))
        for diagnostic in inspection.diagnostics:
            print(f"- [{diagnostic.level}] {diagnostic.code}: {diagnostic.message}")
    return code


def cmd_project_check(args: argparse.Namespace) -> int:
    result = check_project(_path(args))
    payload = _envelope("project.check", result)
    if args.json:
        _emit(payload, True)
    else:
        for check in result.get("checks", []):
            print(f"- {check.get('name')}: {check.get('status', 'ok')} — {check.get('message', '')}")
        for line in _diagnostics_lines(result):
            print(line)
    return _exit_code(payload)


def cmd_project_list(args: argparse.Namespace) -> int:
    paths = args.paths or [str(Path(unit["path"])) for binding in federation.list_bindings() for unit in binding.get("units", [])]
    items = []
    for path in paths:
        detected = onboarding_detect(Path(path))
        items.append({"path": str(Path(path)), "state": detected.get("state"), "version": detected.get("installed_version"), "stacks": detected.get("stacks", {}).get("domains", {})})
    payload = envelope_ok("project.list", {"projects": items})
    _emit(payload, args.json, [f"{item['path']} · {item['state']}" for item in items])
    return 0


def cmd_detect(args: argparse.Namespace) -> int:
    payload = envelope_ok("onboarding.detect", onboarding_detect(_path(args)))
    if args.json:
        _emit(payload, True)
    else:
        data = payload["data"]
        print(f"State: {data['state']} | version: {data.get('installed_version') or '-'} -> {data.get('kit_version')}")
        for item in data.get("recommended_actions", []):
            print(f"- action: {item}")
    return 0


# ── gates ───────────────────────────────────────────────────────────────────
def cmd_gates_catalog(args: argparse.Namespace) -> int:
    try:
        from ..engine.gates.catalog import catalog as gates_catalog

        data = gates_catalog(group=args.group, stack=args.stack, category=args.category)
    except Exception as exc:  # noqa: BLE001
        payload = envelope_error("gates.catalog", [str(exc)], error_code="gates.catalog-error")
        if args.json:
            _emit(payload, True)
        else:
            print(f"gates.catalog error: {exc}", file=sys.stderr)
        return 2
    payload = envelope_ok("gates.catalog", data)
    if args.json:
        _emit(payload, True)
    else:
        for group in data["groups"]:
            print(f"[{group['id']}] {group['title']} ({len(group['gates'])})")
            for gate in group["gates"]:
                hard = "hard" if gate.get("hard_gate") else "soft"
                print(f"  - {gate['id']} · {gate.get('category', '-')} · {gate.get('tier', '-')} · {hard}")
    return 0


def cmd_gates_detect(args: argparse.Namespace) -> int:
    from ..engine.gates.catalog import detect_stacks

    payload = envelope_ok("gates.detect", detect_stacks(_path(args)))
    if args.json:
        _emit(payload, True)
    else:
        for item in payload["data"].get("evidence", []):
            print(f"- {item}")
    return 0


def cmd_gates_status(args: argparse.Namespace) -> int:
    result = gate_service.gates_status(_path(args), workspace_id=getattr(args, "workspace", None))
    payload = _envelope("gates.status", result)
    if args.json:
        _emit(payload, True)
    else:
        data = payload.get("data") or {}
        if payload["status"] == "blocked":
            for line in _diagnostics_lines(data):
                print(line)
        else:
            effective = data.get("effective") or {}
            print(f"Preset: {effective.get('preset')} | digest: {effective.get('effective_config_digest')}")
            for gate in effective.get("gates", []):
                if gate.get("enabled"):
                    print(f"- {gate['id']} ({gate.get('tier')}, {'hard' if gate.get('hard_gate') else 'soft'})")
    return _exit_code(payload)


def _load_yaml_file(path: str) -> dict[str, Any]:
    target = Path(path)
    if not target.is_file():
        raise ValueError(f"config file not found: {path}")
    text = target.read_text(encoding="utf-8")
    data = json.loads(text) if target.suffix == ".json" else parse_yaml(text)
    if not isinstance(data, dict):
        raise ValueError("configuration file must be a mapping/object")
    return data


def cmd_gates_plan(args: argparse.Namespace) -> int:
    if args.config:
        try:
            config = _load_yaml_file(args.config)
        except (OSError, ValueError, YamlError) as exc:
            payload = _blocked("gates.plan", "configuration.invalid", str(exc))
            _emit(payload, args.json)
            return 2
    elif args.preset:
        config = {"schema_version": 1, "preset": args.preset, "auto_detect": True, "gates": {}}
    else:
        config = {"schema_version": 1, "preset": "standard", "auto_detect": True, "gates": {}}
    result = gate_service.gates_plan(_path(args), config, reason=args.reason or "update gates config")
    payload = _envelope("gates.plan", result)
    if args.json:
        _emit(payload, True)
    else:
        data = payload.get("data") or {}
        print(f"plan_id: {data.get('plan_id')}")
        for action in (data.get("plan") or {}).get("actions", []):
            print(f"- {action.get('kind')} {action.get('target')} — {action.get('reason')}")
        for line in _diagnostics_lines(data):
            print(line)
    return _exit_code(payload)


def cmd_gates_apply(args: argparse.Namespace) -> int:
    result = gate_service.gates_apply(_path(args), args.plan_id)
    payload = _envelope("gates.apply", result)
    if args.json:
        _emit(payload, True)
    else:
        print(f"gates.apply: {payload['status']}")
        for line in _diagnostics_lines(payload.get("data")):
            print(line)
    return _exit_code(payload)


def cmd_gates_run(args: argparse.Namespace) -> int:
    legacy = check_legacy(_path(args))
    if legacy is not None:
        payload = _blocked("gates.run", "migration.required", legacy)
        if args.json:
            _emit(payload, True)
        else:
            print(legacy, file=sys.stderr)
        return 2
    result = gate_service.gates_run(
        _path(args),
        stage=args.stage,
        tier=args.tier,
        change_id=args.change,
        workspace_id=getattr(args, "workspace", None),
    )
    payload = _envelope("gates.run", result)
    if args.json:
        _emit(payload, True)
    else:
        report = (payload.get("data") or {}).get("report") or {}
        summary = report.get("summary") or {}
        print(f"gates.run: {payload['status']} (hard failures: {summary.get('hard_failures', 0)}, soft: {summary.get('soft_failures', 0)}, skipped: {summary.get('skipped', 0)})")
        for item in report.get("gates", []):
            print(f"- {item['id']}: {item['status']} ({item.get('duration_ms', 0)}ms)")
            for diag in item.get("diagnostics", []):
                print(f"    [{diag.get('level')}] {diag.get('code')}: {diag.get('message')}")
        if report.get("effective_config_digest") and payload.get("data", {}).get("report_path"):
            print(f"report: {payload['data']['report_path']}")
    return _exit_code(payload)


def check_legacy(path: str) -> str | None:
    from ..engine.onboarding.service import migration_required

    diag = migration_required(Path(path))
    return diag.message if diag else None


def _skill_scope_root(args: argparse.Namespace) -> str | None:
    return getattr(args, "path", None) if getattr(args, "scope", "global") == "project" else None


def _print_skill_plan(payload: dict[str, Any]) -> None:
    data = payload.get("data") or {}
    print(f"{payload.get('operation')}: {payload.get('status')}")
    if data.get("plan_id"):
        print(f"plan_id: {data.get('plan_id')}")
    preview = data.get("preview") or {}
    if isinstance(preview, dict) and preview.get("name"):
        target = preview.get("action_id") or preview.get("name")
        print(f"target: {target} | scope: {preview.get('scope')} | version: {preview.get('version') or '-'}")
    for line in _diagnostics_lines(data):
        print(line)


def cmd_skills_list(args: argparse.Namespace) -> int:
    from ..engine.skills import catalog as skill_catalog

    result = skill_catalog.list_skills(
        _path(args),
        include_disabled=bool(getattr(args, "all", False)),
        locale=getattr(args, "locale", None) or "en",
    )
    payload = _envelope("skill.catalog", result)
    if args.json:
        _emit(payload, True)
    else:
        for skill in result.get("skills") or []:
            print(
                f"- {skill['name']} {skill['version']} [{skill['source']}] "
                f"enabled={skill['enabled']} scripts={len(skill['scripts'])} actions={len(skill['actions'])}"
            )
        for line in _diagnostics_lines(result):
            print(line)
    return _exit_code(payload)


def cmd_skills_import(args: argparse.Namespace) -> int:
    from ..engine.skills import service as skill_service

    scope = getattr(args, "scope", "global")
    project_root = _skill_scope_root(args)
    result = skill_service.skill_import_plan(
        args.source,
        scope,
        project_root=project_root,
        locale=getattr(args, "locale", None) or "en",
    )
    if result.get("status") == "preview" and getattr(args, "confirm", False):
        apply_result = skill_service.skill_import_apply(
            str(result.get("plan_id") or ""),
            confirm=True,
            scope=scope,
            project_root=project_root,
        )
        payload = _envelope("skill.import.apply", apply_result)
    else:
        payload = _envelope("skill.import.plan", result)
    if args.json:
        _emit(payload, True)
    elif payload.get("status") == "preview":
        _print_skill_plan(payload)
    else:
        _print_skill_plan(payload)
    return _exit_code(payload)


def cmd_skills_apply(args: argparse.Namespace) -> int:
    from ..engine.skills import service as skill_service

    result = skill_service.skill_apply(
        args.plan_id,
        confirm=bool(getattr(args, "confirm", False)),
        scope=getattr(args, "scope", "global"),
        project_root=_skill_scope_root(args),
    )
    payload = _envelope("skill.apply", result)
    if args.json:
        _emit(payload, True)
    else:
        _print_skill_plan(payload)
    return _exit_code(payload)


def cmd_skills_remove(args: argparse.Namespace) -> int:
    from ..engine.skills import service as skill_service

    scope = getattr(args, "scope", "global")
    project_root = _skill_scope_root(args)
    result = skill_service.skill_remove_plan(
        args.skill,
        scope=scope,
        project_root=project_root,
    )
    if result.get("status") == "preview" and getattr(args, "confirm", False):
        apply_result = skill_service.skill_remove_apply(
            str(result.get("plan_id") or ""),
            confirm=True,
            scope=scope,
            project_root=project_root,
        )
        payload = _envelope("skill.remove.apply", apply_result)
    else:
        payload = _envelope("skill.remove.plan", result)
    if args.json:
        _emit(payload, True)
    else:
        _print_skill_plan(payload)
    return _exit_code(payload)


def cmd_skills_toggle(args: argparse.Namespace) -> int:
    from ..engine.skills import service as skill_service

    enabled = getattr(args, "skills_command", "") == "enable"
    scope = getattr(args, "scope", "global")
    project_root = _skill_scope_root(args)
    result = skill_service.skill_set_enabled_plan(
        scope=scope,
        skill=getattr(args, "skill", None),
        action_id=getattr(args, "action", None),
        enabled=enabled,
        project_root=project_root,
    )
    if result.get("status") == "preview" and getattr(args, "confirm", False):
        apply_result = skill_service.skill_set_enabled_apply(
            str(result.get("plan_id") or ""),
            confirm=True,
            scope=scope,
            project_root=project_root,
        )
        payload = _envelope("skill.set-enabled.apply", apply_result)
    else:
        payload = _envelope("skill.set-enabled.plan", result)
    if args.json:
        _emit(payload, True)
    else:
        _print_skill_plan(payload)
    return _exit_code(payload)


def cmd_gates_explain(args: argparse.Namespace) -> int:
    try:
        data = gate_service.explain_gate(args.gate_id)
    except gate_service.GatesRunError as exc:
        payload = _blocked("gates.explain", exc.code, exc.message)
        _emit(payload, args.json)
        return 2
    payload = envelope_ok("gates.explain", data)
    if args.json:
        _emit(payload, True)
    else:
        print(f"{data['id']} — {data.get('title')}")
        for param in data.get("parameters", []):
            print(f"  param {param.get('name')} ({param.get('type')}): default={param.get('default')}")
    return 0


# ── doctor / repair / uninstall ─────────────────────────────────────────────
def cmd_doctor(args: argparse.Namespace) -> int:
    result = repair_service.diagnose(_path(args))
    payload = envelope_ok("repair.diagnose", result)
    if args.json:
        _emit(payload, True)
    else:
        for finding in result["findings"]:
            print(f"- [{finding['severity']}] {finding['code']}: {finding['message']}")
            if finding.get("remedy"):
                print(f"    remedy: {finding['remedy']}")
    return 0


def cmd_repair(args: argparse.Namespace) -> int:
    if getattr(args, "repair_command", None) == "apply":
        if not args.plan_id:
            payload = _blocked("repair.apply", "operation.not-found", "--plan-id is required")
            _emit(payload, args.json)
            return 2
        result = repair_service.apply_repair(_path(args), args.plan_id)
        payload = _envelope("repair.apply", result)
        if args.json:
            _emit(payload, True)
        else:
            for item in result.get("results", []):
                print(f"- {item.get('status')} {item.get('target')}")
        return _exit_code(payload)
    result = repair_service.diagnose(_path(args))
    if getattr(args, "apply", False) and result.get("plan_id"):
        outcome = repair_service.apply_repair(_path(args), result["plan_id"])
        payload = _envelope("repair.apply", outcome)
    else:
        payload = envelope_ok("repair.diagnose", result)
    if args.json:
        _emit(payload, True)
    else:
        data = payload.get("data") or {}
        for finding in data.get("findings", []):
            print(f"- [{finding.get('severity')}] {finding.get('code')}: {finding.get('message')}")
        if data.get("plan_id"):
            print(f"plan_id: {data['plan_id']} (run `hek repair apply --plan-id {data['plan_id']}`)")
        for item in data.get("results", []):
            print(f"- {item.get('status')} {item.get('target')}")
    return _exit_code(payload)


def cmd_uninstall(args: argparse.Namespace) -> int:
    sub = getattr(args, "uninstall_command", None) or "plan"
    if sub == "apply":
        if not args.plan_id:
            payload = _blocked("uninstall.apply", "operation.not-found", "--plan-id is required")
            _emit(payload, args.json)
            return 2
        result = apply_uninstall(_path(args), args.plan_id)
        payload = _envelope("uninstall.apply", result)
        if args.json:
            _emit(payload, True)
        else:
            print(f"removed: {len(result.get('removed', []))} · preserved: {len(result.get('preserved', []))}")
        return _exit_code(payload)
    result = plan_uninstall(_path(args), keep_project_facts=not getattr(args, "drop_project_facts", False))
    payload = _envelope("uninstall.plan", result)
    if args.json:
        _emit(payload, True)
    else:
        for item in result.get("removals", []):
            print(f"- delete {item['target']} ({item['reason']})")
        for item in result.get("preserved", []):
            print(f"- keep   {item['target']} ({item['reason']})")
        if result.get("plan_id"):
            print(f"plan_id: {result['plan_id']}")
    return _exit_code(payload)


# ── workspace ───────────────────────────────────────────────────────────────
def cmd_workspace(args: argparse.Namespace) -> int:
    sub = args.ws_command
    if sub == "list":
        payload = envelope_ok("workspace.list", federation.list_workspaces(args.path))
        _emit(payload, args.json, [f"{item['workspace_id']} · primary={item.get('primary_unit_id')} · units={len(item.get('units', []))}" for item in payload["data"]["workspaces"]] or ["no workspaces"])
        return 0
    if sub == "get":
        payload = _envelope("workspace.get", federation.get_workspace(args.workspace_id))
        _emit(payload, args.json, [json.dumps(payload.get("data"), ensure_ascii=False, indent=2) if args.json else f"{payload['status']}"])
        return _exit_code(payload)
    if sub == "validate":
        payload = _envelope("workspace.validate", federation.validate_workspace(args.workspace_id))
        _emit(payload, args.json)
        return _exit_code(payload)
    if sub == "create":
        binding = _load_yaml_file(args.binding)
        result = federation.apply_binding(binding)
        payload = _envelope("workspace.create", result)
        _emit(payload, args.json)
        return _exit_code(payload)
    if sub == "update":
        units = _load_yaml_file(args.units) if args.units else None
        if isinstance(units, dict):
            units = units.get("units")
        result = federation.update_workspace(args.workspace_id, name=args.name, units=units)
        payload = _envelope("workspace.update", result)
        _emit(payload, args.json)
        return _exit_code(payload)
    if sub == "remove":
        payload = _envelope("workspace.remove", federation.remove_workspace(args.workspace_id))
        _emit(payload, args.json)
        return _exit_code(payload)
    if sub == "relink":
        result = federation.relink_workspace(args.workspace_id, args.unit_id, args.path)
        payload = envelope_ok("workspace.relink", result) if result.get("ok") else _blocked("workspace.relink", (result.get("diagnostics") or [{}])[0].get("code", "workspace.path-missing"), "; ".join(result.get("errors") or ["relink failed"]))
        _emit(payload, args.json)
        return _exit_code(payload)
    if sub == "apply-binding":
        binding = _load_yaml_file(args.binding)
        payload = _envelope("workspace.apply-binding", federation.apply_binding(binding))
        _emit(payload, args.json)
        return _exit_code(payload)
    if sub == "brief":
        workspace_id = args.workspace_id or __import__("os").environ.get("HEK_WORKSPACE_ID", "")
        if not workspace_id:
            payload = _blocked("workspace.brief", "workspace.membership-invalid", "workspace_id or HEK_WORKSPACE_ID is required")
            _emit(payload, args.json)
            return 2
        result = federation.workspace_brief(workspace_id, root=args.path)
        payload = _envelope("workspace.brief", result)
        if args.json:
            _emit(payload, True)
        else:
            data = payload.get("data") or {}
            brief = data.get("brief")
            if brief:
                print(f"Workspace {brief['workspace_id']} · primary {brief['primary_unit_id']} · writable {', '.join(brief['session']['writable_units'])}")
            else:
                print(payload["status"])
        return _exit_code(payload)
    if sub == "status":
        payload = _envelope("workspace.status", federation.workspace_status(args.workspace_id))
        if args.json:
            _emit(payload, True)
        else:
            data = payload.get("data") or {}
            print(f"Workspace {args.workspace_id}: {data.get('health')} · primary={data.get('primary_unit_id')}")
            for unit in data.get("units", []):
                print(f"- {unit['unit_id']}: {unit['status']} · changes={unit.get('changes', 0)} · pending={unit.get('pending_files', 0)}")
            for diag in data.get("diagnostics", []):
                print(f"  [{diag.get('level')}] {diag.get('code')}: {diag.get('message')}")
        return _exit_code(payload)
    if sub == "verify":
        payload = _envelope("workspace.verify", federation.workspace_verify(args.workspace_id))
        if args.json:
            _emit(payload, True)
        else:
            for diag in (payload.get("data") or {}).get("diagnostics", []):
                print(f"- [{diag.get('level')}] {diag.get('code')}: {diag.get('message')}")
            print(payload["status"])
        return _exit_code(payload)
    if sub == "compat":
        from ..engine.federation.compat import check_workspace_compat

        result = check_workspace_compat(args.workspace_id)
        payload = _envelope("workspace.compat", {"status": "ok" if result["ok"] else "blocked", "exit_code": 0 if result["ok"] else 2, **result})
        if args.json:
            _emit(payload, True)
        else:
            for diag in result.get("diagnostics", []):
                print(f"- [{diag.get('level')}] {diag.get('code')}: {diag.get('message')}")
            print(payload["status"])
        return _exit_code(payload)
    if sub == "graph":
        payload = _envelope("workspace.graph", federation.workspace_graph(args.workspace_id))
        if args.json:
            _emit(payload, True)
        else:
            for edge in (payload.get("data") or {}).get("edges", []):
                print(f"- {edge.get('provider')} -> {edge.get('consumer')} · {edge.get('contract')} ({edge.get('status')})")
        return _exit_code(payload)
    if sub == "run-gates":
        payload = _envelope("workspace.run-gates", board_run_gates(args.workspace_id, stage=args.stage, tier=args.tier))
        if args.json:
            _emit(payload, True)
        else:
            for unit in (payload.get("data") or {}).get("units", []):
                print(f"- {unit['unit_id']}: {unit.get('status')}")
        return _exit_code(payload)
    if sub == "guard":
        env = __import__("os").environ
        result = guard_path(args.path, session_root=args.session_root, env=env)
        payload = _envelope("workspace.guard", result)
        if args.json:
            _emit(payload, True)
        else:
            print(f"{payload['status']}: {(payload.get('data') or {}).get('message', '')}")
        return _exit_code(payload)
    if sub == "session-config":
        result = build_session(args.workspace_id, root=args.path)
        payload = _envelope("workspace.session-config", result)
        if args.json:
            _emit(payload, True)
        else:
            data = payload.get("data") or {}
            for key, value in (data.get("env") or {}).items():
                print(f"{key}={value}")
        return _exit_code(payload)
    if sub == "add-member":
        result = federation.add_member_plan(args.workspace_id, args.path, primary=(True if args.primary else None), unit_id=args.unit_id, unit_kind=args.unit_kind)
        payload = _envelope("workspace.set-membership", result)
        if args.json:
            _emit(payload, True)
        else:
            print(f"{payload['status']} · next: {result.get('next_action') or 'apply'}")
            if result.get("prefill"):
                print("prefill:", json.dumps(result["prefill"], ensure_ascii=False))
            if result.get("plan_id"):
                print(f"plan_id: {result['plan_id']}")
        return _exit_code(payload)
    if sub == "apply-member":
        result = federation.apply_member_plan(args.workspace_id, args.path, args.plan_id)
        payload = _envelope("workspace.set-membership.apply", result)
        _emit(payload, args.json)
        return _exit_code(payload)
    if sub == "remove-member":
        result = federation.remove_member_plan(args.workspace_id, args.unit_id, new_primary_unit_id=args.new_primary)
        payload = _envelope("workspace.set-membership", result)
        _emit(payload, args.json)
        return _exit_code(payload)
    if sub == "apply-remove-member":
        result = federation.apply_remove_member(args.workspace_id, args.plan_id)
        payload = _envelope("workspace.set-membership.apply", result)
        _emit(payload, args.json)
        return _exit_code(payload)
    if sub == "set-primary":
        result = federation.set_primary_plan(args.workspace_id, args.unit_id)
        payload = _envelope("workspace.set-primary", result)
        if args.json:
            _emit(payload, True)
        else:
            print(f"{payload['status']} · plan_id: {result.get('plan_id')}")
        return _exit_code(payload)
    if sub == "set-primary-apply":
        result = federation.set_primary_apply(args.workspace_id, args.plan_id)
        payload = _envelope("workspace.set-primary.apply", result)
        _emit(payload, args.json)
        return _exit_code(payload)
    if sub == "board":
        result = board(args.workspace_id, page=args.page, page_size=args.page_size)
        if result.get("status") == "ok":
            payload = envelope_ok("workspace.board", result.get("data"))
        else:
            payload = _envelope("workspace.board", result)
        if args.json:
            _emit(payload, True)
        else:
            data = payload.get("data") or {}
            print(f"Workspace {args.workspace_id}: {data.get('health')} · changes={data.get('changes_total')}")
        return _exit_code(payload)
    if sub == "commit-summary":
        payload = _envelope("workspace.commit-summary", federation.board_commit_summary(args.workspace_id))
        _emit(payload, args.json)
        return _exit_code(payload)
    payload = _blocked("workspace", "configuration.invalid", f"unknown workspace command: {sub}")
    _emit(payload, args.json)
    return 2


def cmd_git(args: argparse.Namespace) -> int:
    sub = args.git_command
    if sub == "status":
        payload = _envelope("git.status", gitops.git_status(args.repo))
        if args.json:
            _emit(payload, True)
        else:
            data = payload.get("data") or {}
            print(f"{data.get('branch')} · pending {data.get('pending_count')}")
            for item in data.get("files", []):
                print(f"  {item['code']} {item['path']}")
        return _exit_code(payload)
    if sub == "diff":
        payload = _envelope("git.diff", gitops.git_diff(args.repo, files=args.files, staged=args.staged))
        if args.json:
            _emit(payload, True)
        else:
            print((payload.get("data") or {}).get("diff", ""))
        return _exit_code(payload)
    if sub == "commit":
        result = gitops.git_commit(args.repo, files=args.files or [], message=args.message or "")
        payload = _envelope("git.commit", result)
        _emit(payload, args.json)
        return _exit_code(payload)
    payload = _blocked("git", "configuration.invalid", f"unknown git command: {sub}")
    _emit(payload, args.json)
    return 2


def cmd_preset(args: argparse.Namespace) -> int:
    sub = args.preset_command
    if sub == "validate":
        try:
            data = _load_yaml_file(args.file)
        except (OSError, ValueError, YamlError) as exc:
            payload = _blocked("preset.validate", "configuration.invalid", str(exc))
            _emit(payload, args.json)
            return 2
        result = validate_preset(data)
        payload = _blocked("preset.validate", "configuration.invalid", "; ".join(result["errors"])) if not result["ok"] else envelope_ok("preset.validate", result)
        _emit(payload, args.json)
        return _exit_code(payload)
    if sub == "export":
        try:
            preset = export_preset(_path(args), name=args.name)
        except PresetError as exc:
            payload = _blocked("preset.export", exc.code, exc.message)
            _emit(payload, args.json)
            return 2
        payload = envelope_ok("preset.export", {"preset": preset})
        if args.json:
            _emit(payload, True)
        else:
            print(json.dumps(preset, ensure_ascii=False, indent=2))
        return 0
    if sub == "prefill":
        try:
            data = _load_yaml_file(args.file)
            prefill = prefill_from_preset(data)
        except (OSError, ValueError, YamlError, PresetError) as exc:
            payload = _blocked("preset.prefill", "configuration.invalid", str(exc))
            _emit(payload, args.json)
            return 2
        _emit(envelope_ok("preset.prefill", prefill), args.json, [json.dumps(prefill, ensure_ascii=False, indent=2)])
        return 0
    payload = _blocked("preset", "configuration.invalid", f"unknown preset command: {sub}")
    _emit(payload, args.json)
    return 2


def cmd_backup(args: argparse.Namespace) -> int:
    root = _path(args)
    if args.backup_command == "restore":
        from ..kernel.backup import restore_backup

        try:
            restored = restore_backup(root, args.backup_id)
        except FileNotFoundError as exc:
            payload = _blocked("backup.restore", "backup.not-found", str(exc))
            _emit(payload, args.json)
            return 2
        _emit(envelope_ok("backup.restore", restored), args.json)
        return 0
    items = list_backups(root)
    payload = envelope_ok("backup.list", {"backups": items})
    if args.json:
        _emit(payload, True)
    else:
        for item in items:
            print(
                f"- {item.get('id')} · {item.get('operation')} · "
                f"{format_display_time(item.get('created_at'))}"
            )
    return 0


def cmd_support(args: argparse.Namespace) -> int:
    result = oplog.export_support_bundle(_path(args), args.output)
    payload = envelope_ok("support.export", {"path": result["path"], "contents": result["contents"]})
    _emit(payload, args.json, [result["path"]])
    return 0


def cmd_eval(args: argparse.Namespace) -> int:
    from ..engine import evaluation

    try:
        result = evaluation.run_evaluation(
            getattr(args, "project", None) or ".",
            args.manifest,
            project=getattr(args, "project", None),
            out_path=getattr(args, "out", None),
            bundle_dir=getattr(args, "bundle", None),
        )
    except evaluation.EvaluationError as exc:
        payload = envelope_error(
            "eval.report",
            str(exc),
            error_code="eval.manifest-invalid",
            status="blocked",
            exit_code=2,
        )
        _emit(payload, bool(getattr(args, "json", False)), [str(exc)])
        return 2
    payload = _envelope("eval.report", result)
    report = result.get("report") if isinstance(result.get("report"), dict) else {}
    totals = report.get("totals") if isinstance(report.get("totals"), dict) else {}
    lines = [f"{report.get('name', 'eval')}: {totals.get('passed', 0)}/{totals.get('tasks', 0)} tasks passed"]
    for key in ("report_path", "bundle_path"):
        value = result.get(key)
        if value:
            lines.append(str(value))
    _emit(payload, bool(getattr(args, "json", False)), lines)
    return 0


def cmd_api(args: argparse.Namespace) -> int:
    from ..api.server import serve_stdio

    if not args.stdio:
        print("usage: hek api --stdio", file=sys.stderr)
        return 2
    return serve_stdio()


def cmd_mcp(args: argparse.Namespace) -> int:
    from ..mcp.server import serve_stdio

    return serve_stdio()


def cmd_hook(args: argparse.Namespace) -> int:
    """Run an installed agent governance hook (plain stdin JSON -> exit code, no envelope)."""
    from ..engine.hooks import dispatch_claude_hook

    event = getattr(args, "hook_command", None) or ""
    raw = sys.stdin.buffer.read() if hasattr(sys.stdin, "buffer") else sys.stdin.read().encode("utf-8", errors="replace")
    stdin_text = raw.decode("utf-8", errors="replace")
    code, stdout, stderr = dispatch_claude_hook(event, stdin_text)
    if stdout:
        sys.stdout.write(stdout)
    if stderr:
        sys.stderr.write(stderr)
    return code


def cmd_knowledge_list(args: argparse.Namespace) -> int:
    from ..engine import knowledge

    result = knowledge.list_knowledge(
        _path(args),
        status=None if getattr(args, "all", False) else "active",
        scope="global" if getattr(args, "global_only", False) else "",
    )
    payload = _envelope("knowledge.list", result)
    _emit(payload, True)
    return _exit_code(payload)


def cmd_knowledge_search(args: argparse.Namespace) -> int:
    from ..engine import knowledge

    result = knowledge.search_knowledge(
        _path(args),
        keywords=list(getattr(args, "keywords", []) or []),
        paths=list(getattr(args, "paths", []) or []),
        kinds=list(getattr(args, "kinds", []) or []),
        scope=str(getattr(args, "scope", "") or ""),
        limit=getattr(args, "limit", knowledge.DEFAULT_LIMIT) or knowledge.DEFAULT_LIMIT,
    )
    payload = _envelope("knowledge.search", result)
    _emit(payload, True)
    return _exit_code(payload)


def cmd_knowledge_read(args: argparse.Namespace) -> int:
    from ..engine import knowledge

    result = knowledge.get_knowledge(
        _path(args),
        args.id,
        scope="global" if getattr(args, "global_only", False) else None,
    )
    payload = _envelope("knowledge.read", result)
    _emit(payload, True)
    return _exit_code(payload)


def cmd_knowledge_preflight(args: argparse.Namespace) -> int:
    from ..engine import knowledge

    result = knowledge.preflight_knowledge(
        _path(args),
        args.change_id,
        keywords=list(getattr(args, "keywords", []) or []),
        paths=list(getattr(args, "paths", []) or []),
        kinds=list(getattr(args, "kinds", []) or []),
        scope=str(getattr(args, "scope", "") or ""),
        limit=getattr(args, "limit", knowledge.DEFAULT_LIMIT) or knowledge.DEFAULT_LIMIT,
    )
    payload = _envelope("knowledge.preflight", result)
    _emit(payload, True)
    return _exit_code(payload)


# ── parser ──────────────────────────────────────────────────────────────────
def _add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--path", "--project-root", dest="path", default=None)
    parser.add_argument("--json", action="store_true")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="hek", description="HEK v2 Python Core CLI (non-initialization commands)")
    parser.add_argument("-v", "--version", action="store_true", help="print version")
    parser.add_argument("--json", action="store_true", dest="version_json", help="with --version: print version envelope JSON")
    sub = parser.add_subparsers(dest="command")

    env_parser = sub.add_parser("environment", help="probe runtime and external prerequisites")
    env_parser.add_argument("--json", action="store_true")
    env_parser.set_defaults(handler=cmd_environment)

    project = sub.add_parser("project", help="project inspection and checks")
    project_sub = project.add_subparsers(dest="project_command")
    inspect_parser = project_sub.add_parser("inspect", help="read-only project inspection")
    inspect_parser.add_argument("--path", default=None)
    inspect_parser.add_argument("--json", action="store_true")
    inspect_parser.set_defaults(handler=cmd_project_inspect)
    check_parser = project_sub.add_parser("check", help="deterministic project check")
    _add_common(check_parser)
    check_parser.set_defaults(handler=cmd_project_check)
    list_parser = project_sub.add_parser("list", help="inspect registered/bound projects")
    list_parser.add_argument("--paths", nargs="*")
    list_parser.add_argument("--json", action="store_true")
    list_parser.set_defaults(handler=cmd_project_list)

    detect_parser = sub.add_parser("detect", help="read-only onboarding state detection")
    _add_common(detect_parser)
    detect_parser.set_defaults(handler=cmd_detect)

    check = sub.add_parser("check", help="deterministic project check (kit, context, policy, gates)")
    _add_common(check)
    check.set_defaults(handler=cmd_project_check)

    doctor = sub.add_parser("doctor", help="read-only diagnosis with findings")
    _add_common(doctor)
    doctor.set_defaults(handler=cmd_doctor)

    repair = sub.add_parser("repair", help="diagnose or apply per-item repairs")
    repair_sub = repair.add_subparsers(dest="repair_command")
    repair_diag = repair_sub.add_parser("diagnose", help="diagnose findings and preview repairs")
    _add_common(repair_diag)
    repair_diag.set_defaults(handler=cmd_repair)
    repair_apply = repair_sub.add_parser("apply", help="apply a repair plan by id")
    _add_common(repair_apply)
    repair_apply.add_argument("--plan-id", required=True)
    repair_apply.set_defaults(handler=cmd_repair)
    _add_common(repair)
    repair.add_argument("--apply", action="store_true", help="apply the generated plan immediately")
    repair.set_defaults(handler=cmd_repair, repair_command=None)

    uninstall = sub.add_parser("uninstall", help="receipt-driven uninstall (plan/apply)")
    uninstall_sub = uninstall.add_subparsers(dest="uninstall_command")
    uninstall_plan = uninstall_sub.add_parser("plan", help="preview uninstall removals/preserved files")
    _add_common(uninstall_plan)
    uninstall_plan.add_argument("--drop-project-facts", action="store_true", help="also remove project facts (default: keep)")
    uninstall_plan.set_defaults(handler=cmd_uninstall)
    uninstall_apply = uninstall_sub.add_parser("apply", help="apply an uninstall plan")
    _add_common(uninstall_apply)
    uninstall_apply.add_argument("--plan-id", required=True)
    uninstall_apply.set_defaults(handler=cmd_uninstall)
    _add_common(uninstall)
    uninstall.add_argument("--drop-project-facts", action="store_true")
    uninstall.set_defaults(handler=cmd_uninstall, uninstall_command=None)

    gates = sub.add_parser("gates", help="gate catalog, config and execution")
    gates_sub = gates.add_subparsers(dest="gates_command")
    catalog_parser = gates_sub.add_parser("catalog", help="list gate catalog")
    catalog_parser.add_argument("--group", "--domain", dest="group", default=None)
    catalog_parser.add_argument("--stack", default=None)
    catalog_parser.add_argument("--category", default=None)
    catalog_parser.add_argument("--json", action="store_true")
    catalog_parser.set_defaults(handler=cmd_gates_catalog)
    p = gates_sub.add_parser("detect", help="gates detect")
    _add_common(p)
    p.set_defaults(handler=cmd_gates_detect)
    p = gates_sub.add_parser("status", help="gates status")
    _add_common(p)
    p.add_argument("--workspace", default=None, help="HEK workspace id (applies workspace default gates layer)")
    p.set_defaults(handler=cmd_gates_status)
    p = gates_sub.add_parser("plan", help="plan gates.yaml changes")
    _add_common(p)
    p.add_argument("--config", default=None, help="gates.yaml/json file to apply")
    p.add_argument("--preset", default=None)
    p.add_argument("--reason", default=None)
    p.set_defaults(handler=cmd_gates_plan)
    p = gates_sub.add_parser("apply", help="apply a gates config plan")
    _add_common(p)
    p.add_argument("--plan-id", required=True)
    p.set_defaults(handler=cmd_gates_apply)
    p = gates_sub.add_parser("run", help="run gates for a stage/tier")
    _add_common(p)
    p.add_argument("--stage", default="review", choices=["review", "sync"])
    p.add_argument("--tier", default="normal", choices=["fast", "normal", "deep"])
    p.add_argument("--change", default=None)
    p.add_argument("--workspace", default=None, help="HEK workspace id (applies workspace default gates layer)")
    p.set_defaults(handler=cmd_gates_run)
    p = gates_sub.add_parser("explain", help="explain a gate manifest")
    p.add_argument("gate_id")
    p.add_argument("--json", action="store_true")
    p.set_defaults(handler=cmd_gates_explain)
    gates.set_defaults(handler=lambda args: _missing_subcommand(args, "gates"))

    skills = sub.add_parser("skills", help="skill pack catalog, import and management")
    skills_sub = skills.add_subparsers(dest="skills_command")
    p = skills_sub.add_parser("list", help="list effective skills")
    p.add_argument("--path", default=".")
    p.add_argument("--all", action="store_true", help="include disabled installed skills")
    p.add_argument("--locale", default=None)
    p.add_argument("--json", action="store_true")
    p.set_defaults(handler=cmd_skills_list)
    p = skills_sub.add_parser("import", help="plan (and optionally apply) a skill pack import/update")
    p.add_argument("source")
    p.add_argument("--scope", choices=["global", "project"], default="global")
    p.add_argument("--path", default=None, help="project root for project scope")
    p.add_argument("--confirm", action="store_true", help="apply the plan immediately after preview")
    p.add_argument("--locale", default=None)
    p.add_argument("--json", action="store_true")
    p.set_defaults(handler=cmd_skills_import)
    p = skills_sub.add_parser("apply", help="apply a stored skill plan")
    p.add_argument("--plan-id", required=True)
    p.add_argument("--scope", choices=["global", "project"], default="global")
    p.add_argument("--path", default=None, help="project root for project scope")
    p.add_argument("--confirm", action="store_true")
    p.add_argument("--json", action="store_true")
    p.set_defaults(handler=cmd_skills_apply)
    p = skills_sub.add_parser("remove", help="plan (and optionally apply) removing an imported skill")
    p.add_argument("skill")
    p.add_argument("--scope", choices=["global", "project"], default="global")
    p.add_argument("--path", default=None, help="project root for project scope")
    p.add_argument("--confirm", action="store_true")
    p.add_argument("--json", action="store_true")
    p.set_defaults(handler=cmd_skills_remove)
    for command_name in ("enable", "disable"):
        p = skills_sub.add_parser(command_name, help=f"{command_name} an imported skill or a single action")
        p.add_argument("skill", nargs="?", default=None)
        p.add_argument("--action", default=None, help="qualified action id (<skill>.<action>)")
        p.add_argument("--scope", choices=["global", "project"], default="global")
        p.add_argument("--path", default=None, help="project root for project scope")
        p.add_argument("--confirm", action="store_true")
        p.add_argument("--json", action="store_true")
        p.set_defaults(handler=cmd_skills_toggle)
    skills.set_defaults(handler=lambda args: _missing_subcommand(args, "skills"))

    ws = sub.add_parser("workspace", help="workspace federation operations")
    ws_sub = ws.add_subparsers(dest="ws_command")
    p = ws_sub.add_parser("list", help="list local workspace bindings")
    p.add_argument("--path", default=None)
    p.add_argument("--json", action="store_true")
    p.set_defaults(handler=cmd_workspace)
    p = ws_sub.add_parser("get", help="show workspace binding + validation")
    p.add_argument("workspace_id")
    p.add_argument("--json", action="store_true")
    p.set_defaults(handler=cmd_workspace)
    p = ws_sub.add_parser("validate", help="validate workspace binding + coordination")
    p.add_argument("workspace_id")
    p.add_argument("--json", action="store_true")
    p.set_defaults(handler=cmd_workspace)
    p = ws_sub.add_parser("create", help="create a workspace binding from a binding file")
    p.add_argument("--binding", required=True)
    p.add_argument("--json", action="store_true")
    p.set_defaults(handler=cmd_workspace)
    p = ws_sub.add_parser("update", help="update name/units of a binding")
    p.add_argument("workspace_id")
    p.add_argument("--name", default=None)
    p.add_argument("--units", default=None)
    p.add_argument("--json", action="store_true")
    p.set_defaults(handler=cmd_workspace)
    p = ws_sub.add_parser("remove", help="remove a local binding and briefs")
    p.add_argument("workspace_id")
    p.add_argument("--json", action="store_true")
    p.set_defaults(handler=cmd_workspace)
    p = ws_sub.add_parser("relink", help="relink a member path and regenerate briefs")
    p.add_argument("workspace_id")
    p.add_argument("--unit-id", required=True)
    p.add_argument("--path", required=True)
    p.add_argument("--json", action="store_true")
    p.set_defaults(handler=cmd_workspace)
    p = ws_sub.add_parser("apply-binding", help="apply a binding document")
    p.add_argument("--binding", required=True)
    p.add_argument("--json", action="store_true")
    p.set_defaults(handler=cmd_workspace)
    p = ws_sub.add_parser("brief", help="generate/read workspace brief for a member repo")
    p.add_argument("--workspace-id", default=None)
    p.add_argument("--path", default=None)
    p.add_argument("--json", action="store_true")
    p.set_defaults(handler=cmd_workspace)
    for name in ("status", "verify", "compat", "graph", "commit-summary", "board"):
        p = ws_sub.add_parser(name, help=f"workspace {name}")
        p.add_argument("workspace_id")
        p.add_argument("--json", action="store_true")
        if name == "board":
            p.add_argument("--page", type=int, default=1)
            p.add_argument("--page-size", type=int, default=50)
        p.set_defaults(handler=cmd_workspace)
    p = ws_sub.add_parser("run-gates", help="run gates across workspace members")
    p.add_argument("workspace_id")
    p.add_argument("--stage", default="review")
    p.add_argument("--tier", default="normal")
    p.add_argument("--json", action="store_true")
    p.set_defaults(handler=cmd_workspace)
    p = ws_sub.add_parser("guard", help="check a write target against session boundaries")
    p.add_argument("--path", required=True)
    p.add_argument("--session-root", default=None)
    p.add_argument("--json", action="store_true")
    p.set_defaults(handler=cmd_workspace)
    p = ws_sub.add_parser("session-config", help="show workspace session env (primary only)")
    p.add_argument("workspace_id")
    p.add_argument("--path", default=None)
    p.add_argument("--json", action="store_true")
    p.set_defaults(handler=cmd_workspace)
    p = ws_sub.add_parser("add-member", help="plan adding a member (routes uninitialized to onboarding)")
    p.add_argument("workspace_id")
    p.add_argument("--path", required=True)
    p.add_argument("--primary", action="store_true")
    p.add_argument("--unit-id", default=None)
    p.add_argument("--unit-kind", default=None)
    p.add_argument("--json", action="store_true")
    p.set_defaults(handler=cmd_workspace)
    p = ws_sub.add_parser("apply-member", help="apply an add-member identity plan")
    p.add_argument("workspace_id")
    p.add_argument("--path", required=True)
    p.add_argument("--plan-id", required=True)
    p.add_argument("--json", action="store_true")
    p.set_defaults(handler=cmd_workspace)
    p = ws_sub.add_parser("remove-member", help="plan removing a member")
    p.add_argument("workspace_id")
    p.add_argument("--unit-id", required=True)
    p.add_argument("--new-primary", default=None)
    p.add_argument("--json", action="store_true")
    p.set_defaults(handler=cmd_workspace)
    p = ws_sub.add_parser("apply-remove-member", help="apply removing a member")
    p.add_argument("workspace_id")
    p.add_argument("--plan-id", required=True)
    p.add_argument("--json", action="store_true")
    p.set_defaults(handler=cmd_workspace)
    p = ws_sub.add_parser("set-primary", help="plan changing workspace primary")
    p.add_argument("workspace_id")
    p.add_argument("--unit-id", required=True)
    p.add_argument("--json", action="store_true")
    p.set_defaults(handler=cmd_workspace)
    p = ws_sub.add_parser("set-primary-apply", help="apply primary change plan")
    p.add_argument("workspace_id")
    p.add_argument("--plan-id", required=True)
    p.add_argument("--json", action="store_true")
    p.set_defaults(handler=cmd_workspace)
    ws.set_defaults(handler=lambda args: _missing_subcommand(args, "workspace"))

    git = sub.add_parser("git", help="per-repository status/diff/commit operations")
    git_sub = git.add_subparsers(dest="git_command")
    p = git_sub.add_parser("status", help="git status summary")
    p.add_argument("--repo", required=True)
    p.add_argument("--json", action="store_true")
    p.set_defaults(handler=cmd_git)
    p = git_sub.add_parser("diff", help="git diff")
    p.add_argument("--repo", required=True)
    p.add_argument("--files", nargs="*")
    p.add_argument("--staged", action="store_true")
    p.add_argument("--json", action="store_true")
    p.set_defaults(handler=cmd_git)
    p = git_sub.add_parser("commit", help="commit selected files in one repository")
    p.add_argument("--repo", required=True)
    p.add_argument("--files", nargs="+", required=True)
    p.add_argument("--message", required=True)
    p.add_argument("--json", action="store_true")
    p.set_defaults(handler=cmd_git)
    git.set_defaults(handler=lambda args: _missing_subcommand(args, "git"))

    preset = sub.add_parser("preset", help="init preset validation/export")
    preset_sub = preset.add_subparsers(dest="preset_command")
    p = preset_sub.add_parser("validate", help="validate a preset file")
    p.add_argument("--file", required=True)
    p.add_argument("--json", action="store_true")
    p.set_defaults(handler=cmd_preset)
    p = preset_sub.add_parser("export", help="export a sanitized preset from a project")
    _add_common(p)
    p.add_argument("--name", default=None)
    p.set_defaults(handler=cmd_preset)
    p = preset_sub.add_parser("prefill", help="show wizard prefill from a preset")
    p.add_argument("--file", required=True)
    p.add_argument("--json", action="store_true")
    p.set_defaults(handler=cmd_preset)
    preset.set_defaults(handler=lambda args: _missing_subcommand(args, "preset"))

    backup = sub.add_parser("backup", help="list/restore pre-apply backups")
    backup_sub = backup.add_subparsers(dest="backup_command")
    p = backup_sub.add_parser("list", help="list backups")
    _add_common(p)
    p.set_defaults(handler=cmd_backup)
    p = backup_sub.add_parser("restore", help="restore a backup")
    _add_common(p)
    p.add_argument("--backup-id", required=True)
    p.set_defaults(handler=cmd_backup)
    backup.set_defaults(handler=cmd_backup)

    support = sub.add_parser("support", help="export redacted support bundle")
    _add_common(support)
    support.add_argument("--output", default=None)
    support.set_defaults(handler=cmd_support)

    eval_parser = sub.add_parser("eval", help="blind/heldout evaluation assets and reports")
    eval_sub = eval_parser.add_subparsers(dest="eval_command")
    p = eval_sub.add_parser("report", help="run an eval.yaml manifest and write a report/bundle")
    p.add_argument("--manifest", required=True)
    p.add_argument("--project", default=None)
    p.add_argument("--out", default=None)
    p.add_argument("--bundle", default=None)
    p.add_argument("--json", action="store_true")
    p.set_defaults(handler=cmd_eval)
    eval_parser.set_defaults(handler=lambda args: _missing_subcommand(args, "eval"))

    hook = sub.add_parser("hook", help="agent runtime governance hooks (invoked by installed Claude Code hooks)")
    hook_sub = hook.add_subparsers(dest="hook_command")
    p = hook_sub.add_parser("claude-pre-tool", help="Claude Code PreToolUse governance hook (stdin JSON)")
    p.set_defaults(handler=cmd_hook)
    p = hook_sub.add_parser("claude-stop", help="Claude Code Stop governance hook (stdin JSON)")
    p.set_defaults(handler=cmd_hook)
    hook.set_defaults(handler=lambda args: _missing_subcommand(args, "hook"))

    knowledge = sub.add_parser("knowledge", help="advisory knowledge base (read-only commands)")
    knowledge_sub = knowledge.add_subparsers(dest="knowledge_command")
    k_list = knowledge_sub.add_parser("list", help="list knowledge entries (active by default)")
    k_list.add_argument("--project-root", "--root", dest="project_root", default=None)
    k_list.add_argument("--all", action="store_true", help="include draft and archived entries")
    k_list.add_argument("--global", dest="global_only", action="store_true", help="list global entries only")
    k_list.add_argument("--json", action="store_true")
    k_list.set_defaults(handler=cmd_knowledge_list)
    k_search = knowledge_sub.add_parser("search", help="search active knowledge entries by keywords and path prefixes")
    k_search.add_argument("keywords", nargs="*")
    k_search.add_argument("--project-root", "--root", dest="project_root", default=None)
    k_search.add_argument("--path", dest="paths", action="append", default=[], help="project-relative path prefix to match")
    k_search.add_argument("--kind", dest="kinds", action="append", default=[], help="knowledge kind filter (repeatable)")
    k_search.add_argument("--scope", choices=["project", "global"], default="")
    k_search.add_argument("--limit", type=int, default=20)
    k_search.add_argument("--json", action="store_true")
    k_search.set_defaults(handler=cmd_knowledge_search)
    k_read = knowledge_sub.add_parser("read", help="read one knowledge entry with full content")
    k_read.add_argument("id")
    k_read.add_argument("--project-root", "--root", dest="project_root", default=None)
    k_read.add_argument("--global", dest="global_only", action="store_true", help="read the global entry only")
    k_read.add_argument("--json", action="store_true")
    k_read.set_defaults(handler=cmd_knowledge_read)
    k_preflight = knowledge_sub.add_parser("preflight", help="retrieve advisory knowledge for a change and record knowledge-preflight.json")
    k_preflight.add_argument("change_id")
    k_preflight.add_argument("--project-root", "--root", dest="project_root", default=None)
    k_preflight.add_argument("--keyword", dest="keywords", action="append", default=[])
    k_preflight.add_argument("--path", dest="paths", action="append", default=[])
    k_preflight.add_argument("--kind", dest="kinds", action="append", default=[])
    k_preflight.add_argument("--scope", choices=["project", "global"], default="")
    k_preflight.add_argument("--limit", type=int, default=20)
    k_preflight.add_argument("--json", action="store_true")
    k_preflight.set_defaults(handler=cmd_knowledge_preflight)
    knowledge.set_defaults(handler=lambda args: _missing_subcommand(args, "knowledge"))

    api_parser = sub.add_parser("api", help="internal JSON-RPC API (Desktop)")
    api_parser.add_argument("--stdio", action="store_true", help="serve JSON-RPC over stdio")
    api_parser.set_defaults(handler=cmd_api)

    mcp_parser = sub.add_parser("mcp", help="MCP (Model Context Protocol) stdio server for coding agents")
    mcp_parser.set_defaults(handler=cmd_mcp)
    return parser


def _missing_subcommand(args: argparse.Namespace, group: str) -> int:
    payload = _blocked(group, "configuration.invalid", f"a {group} subcommand is required")
    _emit(payload, getattr(args, "json", False))
    return 2


def main(argv: list[str] | None = None) -> int:
    _configure_stdout()
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.version:
        return cmd_version(args)
    handler = getattr(args, "handler", None)
    if handler is None:
        parser.print_help()
        return 0
    return int(handler(args))


if __name__ == "__main__":
    raise SystemExit(main())
