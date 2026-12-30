"""Reusable structured agent session controller for the workspace agent chat.

Owns the structured agent driver turn (via Core ``agent_runtime``), streaming
dock events, inline question/permission cards and session cleanup. No PTY is
used to run the agent or scrape permissions; structured output is shown inline
in the dock feed.
"""

from __future__ import annotations

import os
import re
import shutil
import uuid
from typing import Any, Callable

from PySide6.QtCore import QObject, QTimer

from ..components.desktop_requests.choice_dialog import ChoiceDialog
from ..components.lifecycle.agent_dock import AgentDock
from ..i18n import tr
from ..services import agent_runtime
from ..services.agent_cli import AGENT_SPECS, agent_label
from ..services.desktop_request_service import DesktopRequestService
from ..services.tool_call_filter import should_hide_tool_call


class AgentSessionController(QObject):
    def __init__(
        self,
        parent_widget: object,
        dock: AgentDock | None,
        request_service: DesktopRequestService | None = None,
        *,
        session_kind: str = "workspace",
        persistent_session: bool = False,
        prompt_builder: Callable[[str], str] | None = None,
        activity_detail_provider: Callable[[], str] | None = None,
        on_turn_finished: Callable[[], None] | None = None,
        on_events_changed: Callable[[], None] | None = None,
        event_flusher: Callable[[], None] | None = None,
    ) -> None:
        super().__init__()
        self._parent = parent_widget
        self._dock = dock
        self._request_service = request_service
        self._session_kind = str(session_kind or "workspace")
        self._persistent_session = bool(persistent_session)
        self._prompt_builder = prompt_builder
        self._activity_detail_provider = activity_detail_provider
        self._on_turn_finished = on_turn_finished
        self._on_events_changed = on_events_changed
        self._event_flusher = event_flusher
        self._root = ""
        self._workspace_id: str | None = None
        self._selected_agent_id = ""
        self._session_id = ""
        self._session_env: dict[str, str] = {}
        self._busy = False
        self._turn: Any | None = None
        self._raw_output = ""
        self._stream_text = ""
        self._progress_text = ""
        self._last_error = ""
        self._questions: dict[str, dict[str, Any]] = {}
        self._prompt_dialog: ChoiceDialog | None = None
        self._prompt_dialog_request_id = ""
        self._seen_prompts: set[str] = set()
        self._tool_group_id = ""
        self._reply_received = False
        self._dock_status = "idle"
        self._permission_mode = "approve-all"
        if dock is not None:
            try:
                self._permission_mode = str(
                    getattr(dock, "permission_mode", self._permission_mode)
                    or self._permission_mode
                )
            except Exception:  # noqa: BLE001 - widget may be gone
                pass
        self._tick_count = 0
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(80)
        self._poll_timer.timeout.connect(self._tick)
        if dock is not None:
            for signal_name, slot in (
                ("send_requested", self.send),
                ("action_send_requested", self.send_action),
                ("quick_prompt_requested", self.send),
                ("stop_requested", self.stop),
                ("option_selected", self.on_option),
                ("permission_mode_changed", self.set_permission_mode),
            ):
                signal = getattr(dock, signal_name, None)
                connect = getattr(signal, "connect", None)
                if callable(connect):
                    connect(slot)

    # ── properties / configuration ────────────────────────────────────────
    @property
    def session_id(self) -> str:
        return self._session_id

    @property
    def busy(self) -> bool:
        return self._busy

    @property
    def dock_status(self) -> str:
        return self._dock_status

    @property
    def questions(self) -> dict[str, dict[str, Any]]:
        return self._questions

    @property
    def seen_prompts(self) -> set[str]:
        return self._seen_prompts

    @property
    def reply_received(self) -> bool:
        return self._reply_received

    @property
    def selected_agent_id(self) -> str:
        return self._selected_agent_id

    def set_root(self, root: str, workspace_id: str | None = None) -> None:
        normalized = str(root or "")
        if normalized != self._root:
            self._selected_agent_id = ""
        self._root = normalized
        self._workspace_id = workspace_id

    def set_selected_agent(self, agent_id: str) -> None:
        """Pin the agent used for turns; empty string restores policy detection."""
        candidate = str(agent_id or "").strip().lower()
        self._selected_agent_id = candidate if candidate in AGENT_SPECS else ""

    def set_prompt_builder(self, builder: Callable[[str], str] | None) -> None:
        self._prompt_builder = builder

    def set_on_events_changed(self, callback: Callable[[], None] | None) -> None:
        self._on_events_changed = callback

    def set_on_turn_finished(self, callback: Callable[[], None] | None) -> None:
        self._on_turn_finished = callback

    def set_permission_mode(self, mode: str) -> None:
        """Apply a permission-scope change to the active turn immediately."""
        value = str(mode or "").strip().lower().replace("_", "-")
        if value.startswith("--"):
            value = value[2:]
        if value not in ("approve-all", "approve-reads", "deny-all"):
            value = "approve-all"
        changed = value != self._permission_mode
        self._permission_mode = value
        turn = self._turn
        if turn is not None:
            setter = getattr(turn, "set_permission_mode", None)
            if callable(setter):
                try:
                    setter(value)
                except Exception:  # noqa: BLE001 - turn may already be finished
                    pass
        if changed and self._busy:
            label = tr(f"workflow.agent.permission_mode_{value.replace('-', '_')}")
            self._append_event(
                {
                    "type": "activity",
                    "icon": "tune",
                    "text": tr("workflow.agent.permission_mode_changed", mode=label),
                }
            )

    def append_event(self, event: dict[str, Any]) -> None:
        self._append_event(event)

    # ── agent selection ───────────────────────────────────────────────────
    def agent_id(self) -> str:
        if self._selected_agent_id in AGENT_SPECS:
            return self._selected_agent_id
        value = ""
        policy = os.path.join(self._root, ".hek", "project", "agent-policy.yaml")
        try:
            with open(policy, encoding="utf-8") as handle:
                text = handle.read()
        except OSError:
            text = ""
        match = re.search(
            r"^\s*agent\s*:\s*[\"']?([A-Za-z0-9_-]+)", text, re.MULTILINE
        )
        if match:
            candidate = match.group(1).strip().lower()
            if candidate in AGENT_SPECS:
                return candidate
            if candidate in ("claude-code", "claudecode"):
                return "claude"
            if candidate in ("opencode-cli",):
                return "opencode"
        if agent_runtime.agent_available("claude"):
            return "claude"
        for candidate, (command, _kind) in AGENT_SPECS.items():
            if shutil.which(command) and agent_runtime.agent_available(candidate):
                return candidate
        for candidate, (command, _kind) in AGENT_SPECS.items():
            if shutil.which(command):
                return candidate
        return "claude"

    # ── dock events ───────────────────────────────────────────────────────
    def _append_event(self, event: dict[str, Any]) -> None:
        dock = self._dock
        if dock is None or not isinstance(event, dict):
            return
        try:
            dock.append_event(event)
        except RuntimeError:
            self._dock = None
        self._notify_events()

    def _notify_events(self) -> None:
        callback = self._on_events_changed
        if callback is None:
            return
        try:
            callback()
        except Exception:  # noqa: BLE001 - persistence callbacks are best-effort
            pass

    def _notify_turn_finished(self) -> None:
        callback = self._on_turn_finished
        if callback is None:
            return
        try:
            callback()
        except Exception:  # noqa: BLE001
            pass

    # ── raw output buffer ─────────────────────────────────────────────────
    def _feed_raw(self, text: str) -> None:
        if not text:
            return
        self._raw_output += text

    def output_text(self) -> str:
        return self._raw_output

    # ── Desktop session ───────────────────────────────────────────────────
    def _create_session_env(self) -> dict[str, str]:
        service = self._request_service
        if service is None:
            return {}
        try:
            record = service.create_session(
                self._root, kind=self._session_kind, workspace_id=self._workspace_id
            )
        except Exception:  # noqa: BLE001 - optional session channel
            record = {}
        if not isinstance(record, dict):
            return {}
        session_id = str(record.get("session_id") or "")
        if not session_id:
            return {}
        self._session_id = session_id
        env = record.get("env") if isinstance(record.get("env"), dict) else {}
        self._session_env = {str(key): str(value) for key, value in env.items()}
        self._questions.clear()
        self._seen_prompts.clear()
        self._reply_received = False
        return dict(self._session_env)

    def _ensure_session_env(self) -> dict[str, str]:
        if self._persistent_session and self._session_id and self._session_env:
            return dict(self._session_env)
        return self._create_session_env()

    def _close_prompt_dialog(self, *, cancel: bool = False) -> None:
        dialog = self._prompt_dialog
        request_id = self._prompt_dialog_request_id
        self._prompt_dialog = None
        self._prompt_dialog_request_id = ""
        if dialog is None:
            return
        if cancel and request_id and self._request_service is not None:
            try:
                self._request_service.cancel_user_prompt(self._root, request_id)
            except Exception:  # noqa: BLE001
                pass
        try:
            dialog.blockSignals(True)
            dialog.reject()
            dialog.blockSignals(False)
            dialog.deleteLater()
        except RuntimeError:
            pass

    def _end_session(self) -> None:
        self._close_prompt_dialog(cancel=True)
        self._poll_timer.stop()
        session_id = self._session_id
        self._session_id = ""
        self._session_env = {}
        self._questions.clear()
        self._seen_prompts.clear()
        if session_id and self._request_service is not None:
            try:
                self._request_service.end_session(session_id)
            except Exception:  # noqa: BLE001 - cleanup is best-effort
                pass

    # ── send / receive ────────────────────────────────────────────────────
    def send_action(
        self,
        action_id: str,
        action_label: str,
        action_icon: str,
        user_text: str,
        agent_message: str,
    ) -> None:
        self.send(
            user_text,
            action_id=action_id,
            action_label=action_label,
            action_icon=action_icon,
            agent_message=agent_message,
        )

    def send(
        self,
        text: str,
        *,
        action_id: str = "",
        action_label: str = "",
        action_icon: str = "",
        agent_message: str = "",
    ) -> None:
        display_text = str(text or "").strip()
        action_id = str(action_id or "").strip()
        action_label = str(action_label or "").strip()
        action_icon = str(action_icon or "").strip()
        raw_message = str(agent_message or "").strip()
        if not raw_message:
            raw_message = display_text or action_label
        if not raw_message or not self._root or self._busy:
            return
        dock = self._dock
        if dock is not None:
            user_event: dict[str, Any] = {
                "type": "user",
                "text": display_text,
            }
            if action_id:
                user_event["action_id"] = action_id
            if action_label:
                user_event["action_label"] = action_label
            if action_icon:
                user_event["action_icon"] = action_icon
            try:
                dock.append_event(user_event)
            except RuntimeError:
                self._dock = None
                dock = None
            self._notify_events()
        agent_id = self.agent_id()
        if not agent_runtime.agent_available(agent_id):
            self._append_error(self._runtime_unavailable_message(agent_id))
            self._dock_status = "error"
            self._notify_events()
            return
        prompt = raw_message
        if self._prompt_builder is not None:
            try:
                prompt = str(self._prompt_builder(raw_message) or raw_message)
            except Exception:  # noqa: BLE001
                prompt = raw_message
        if not self._persistent_session:
            self._end_session()
        session_env = self._ensure_session_env()
        self._reply_received = False
        self._tool_group_id = f"tools-{uuid.uuid4().hex[:12]}"
        self._stream_text = ""
        self._progress_text = ""
        self._raw_output = ""
        self._last_error = ""
        if dock is not None:
            dock.start_agent_output(agent_label(agent_id))
            starter = getattr(dock, "start_agent_progress", None)
            if callable(starter):
                try:
                    starter(agent_label(agent_id))
                except RuntimeError:
                    self._dock = None
        permission_mode = self._permission_mode or "approve-all"
        if dock is not None:
            try:
                permission_mode = str(
                    getattr(dock, "permission_mode", permission_mode)
                    or permission_mode
                )
            except Exception:  # noqa: BLE001 - widget may be gone
                permission_mode = self._permission_mode or "approve-all"
        self._permission_mode = permission_mode
        turn = agent_runtime.create_agent_turn(
            root=self._root,
            agent_id=agent_id,
            prompt=prompt,
            session_id=self._session_id,
            session_env=session_env,
            permission_mode=permission_mode,
            permission_handler=None,
            request_service=self._request_service,
        )
        self._turn = turn
        if not turn.start():
            self._turn = None
            self._tool_group_id = ""
            if not self._persistent_session:
                self._end_session()
            if dock is not None:
                finisher = getattr(dock, "finish_agent_progress", None)
                if callable(finisher):
                    try:
                        finisher()
                    except RuntimeError:
                        pass
                dock.finish_agent_output()
                dock.set_busy(False)
                dock.set_status("error")
            self._append_error(
                turn.start_error or self._runtime_unavailable_message(agent_id)
            )
            self._dock_status = "error"
            self._notify_events()
            return
        self._busy = True
        self._dock_status = "running"
        detail = agent_label(agent_id)
        if self._activity_detail_provider is not None:
            try:
                extra = str(self._activity_detail_provider() or "")
                if extra:
                    detail = f"{detail} · {extra}"
            except Exception:  # noqa: BLE001
                pass
        if dock is not None:
            dock.set_busy(True)
            dock.set_status("running")
            dock.append_event(
                {
                    "type": "activity",
                    "icon": "play_circle",
                    "text": tr("workflow.agent.session_started"),
                    "detail": detail,
                }
            )
        self._poll_timer.start()
        self._notify_events()

    def _runtime_unavailable_message(self, agent_id: str) -> str:
        info = agent_runtime.agent_runtime_info(agent_id)
        reason = str(info.get("reason") or "") if isinstance(info, dict) else ""
        remedy = str(info.get("remedy") or "") if isinstance(info, dict) else ""
        if reason:
            return tr(
                "workflow.agent.runtime_unavailable_reason",
                agent=agent_label(agent_id),
                reason=reason,
                remedy=remedy,
            ).strip()
        return tr("workflow.agent.runtime_unavailable", agent=agent_label(agent_id))

    def _append_error(self, message: str) -> None:
        self._last_error = str(message or "")
        self._append_event(
            {
                "type": "error",
                "text": str(message or tr("common.unknown_error")),
            }
        )

    def _tick(self) -> None:
        turn = self._turn
        if turn is not None:
            try:
                items = turn.drain()
            except Exception:  # noqa: BLE001
                items = []
            for kind, payload in items:
                if kind == "event":
                    self._handle_agent_event(payload)
                elif kind == "done":
                    self._handle_turn_done(payload)
        if not self._busy and self._turn is None:
            self._poll_timer.stop()
            return
        self._tick_count += 1
        if self._tick_count % 2 == 0:
            self.poll_prompts()

    def _append_progress(self, text: str) -> None:
        payload = str(text or "")
        if not payload:
            return
        self._progress_text += payload
        dock = self._dock
        if dock is None:
            return
        setter = getattr(dock, "set_agent_progress", None)
        if not callable(setter):
            return
        try:
            setter(self._progress_text)
        except RuntimeError:
            self._dock = None

    def _finish_progress(self) -> None:
        dock = self._dock
        if dock is not None:
            finisher = getattr(dock, "finish_agent_progress", None)
            if callable(finisher):
                try:
                    finisher()
                except RuntimeError:
                    self._dock = None
        self._progress_text = ""

    def _handle_agent_event(self, event: Any) -> None:
        if not isinstance(event, dict):
            return
        kind = str(event.get("type") or "")
        text = str(event.get("text") or "")
        name = str(event.get("name") or "")
        dock = self._dock
        if kind == "message":
            if text:
                self._stream_text += text
                if dock is not None:
                    try:
                        dock.set_agent_output(self._stream_text)
                    except RuntimeError:
                        self._dock = None
                self._append_progress(text)
                self._feed_raw(text)
            return
        if kind == "tool":
            label = name or "tool"
            if should_hide_tool_call(label):
                return
            # Tool calls are shown in the workspace tool group; never
            # duplicate them into the raw/stream text log.
            if dock is not None:
                try:
                    if self._tool_group_id:
                        dock.record_tool_call(self._tool_group_id, label)
                    else:
                        dock.append_event(
                            {
                                "type": "activity",
                                "icon": "build",
                                "text": tr("workflow.agent.tool_call", tool=label),
                            }
                        )
                except RuntimeError:
                    self._dock = None
            return
        if kind == "status":
            # Driver status hints (init / thinking_tokens / raw stream events)
            # are implementation noise; real thought chunks are shown in the
            # typewriter progress block.
            noise = {
                "init",
                "thinking",
                "thinking_tokens",
                "authenticated",
                "raw_model_stream_event",
            }
            stripped = text.strip()
            if stripped and stripped.lower() not in noise:
                self._append_progress(text)
            return
        if kind == "error":
            if text:
                self._append_error(text)

    def _handle_turn_done(self, payload: Any) -> None:
        if not isinstance(payload, dict):
            return
        if not self._busy:
            return
        self._turn = None
        result_text = str(payload.get("text") or self._stream_text or "").strip()
        is_error = bool(payload.get("is_error"))
        error = str(payload.get("error") or "").strip()
        stop_reason = str(payload.get("stop_reason") or "")
        if stop_reason == "cancelled":
            self._tool_group_id = ""
            self._busy = False
            self._dock_status = "idle"
            self._finish_progress()
            return
        if self._reply_received:
            return
        if is_error or (not result_text and error):
            self._finish_error(error or tr("common.unknown_error"))
            return
        if not result_text:
            self._finish_error(tr("workflow.agent.empty_reply"))
            return
        self._apply_reply(result_text)

    def _finish_error(self, message: str) -> None:
        self._tool_group_id = ""
        self._busy = False
        self._dock_status = "error"
        self._finish_progress()
        self._append_error(message)
        dock = self._dock
        agent_name = agent_label(self.agent_id())
        if dock is not None:
            try:
                dock.set_agent_output(self._stream_text or self._raw_output)
                dock.finish_agent_output()
                dock.set_busy(False)
                dock.set_status("error")
                dock.append_event(
                    {
                        "type": "activity",
                        "icon": "error",
                        "text": tr("workflow.agent.session_finished"),
                        "detail": agent_name,
                    }
                )
            except RuntimeError:
                self._dock = None
        if self._persistent_session:
            self._poll_timer.stop()
        else:
            self._end_session()
        self._notify_events()
        self._notify_turn_finished()

    # ── structured questions / permissions ────────────────────────────────
    def poll_prompts(self) -> None:
        service = self._request_service
        session_id = self._session_id
        dock = self._dock
        if service is None or not session_id or dock is None:
            return
        items: list[dict[str, Any]] = []
        lister = getattr(service, "list_session_prompts", None)
        try:
            if callable(lister):
                raw = lister(self._root, session_id=session_id, status="pending")
                if isinstance(raw, list):
                    items.extend(item for item in raw if isinstance(item, dict))
            else:
                for method_name in ("list_user_prompts", "list_agent_permissions"):
                    method = getattr(service, method_name, None)
                    if not callable(method):
                        continue
                    raw = method(self._root, session_id=session_id, status="pending")
                    if isinstance(raw, list):
                        items.extend(item for item in raw if isinstance(item, dict))
        except Exception:  # noqa: BLE001 - prompt polling is best-effort
            return
        changed = False
        for item in items:
            operation = str(item.get("operation") or "")
            if operation not in ("user.prompt", "agent.permission"):
                continue
            if str(item.get("session_id") or "") != session_id:
                continue
            request_id = str(item.get("request_id") or "")
            if not request_id or request_id in self._seen_prompts:
                continue
            self._seen_prompts.add(request_id)
            params = item.get("params") if isinstance(item.get("params"), dict) else {}
            if operation == "agent.permission":
                kind = "permission"
                options: list[dict[str, str]] = []
                for option in params.get("options") or []:
                    if isinstance(option, dict):
                        entry = {
                            "id": str(option.get("id") or ""),
                            "label": str(
                                option.get("label") or option.get("id") or ""
                            ),
                        }
                        if option.get("description"):
                            entry["description"] = str(option.get("description"))
                        if option.get("default"):
                            entry["default"] = True
                        options.append(entry)
                title = str(params.get("title") or tr("workflow.agent.permission_title"))
                text = str(params.get("message") or "")
            else:
                kind = str(params.get("kind") or "confirm")
                options = []
                if kind == "confirm":
                    options = [
                        {
                            "id": "confirm_yes",
                            "label": tr("workflow.agent.confirm_yes"),
                        },
                        {
                            "id": "confirm_no",
                            "label": tr("workflow.agent.confirm_no"),
                        },
                    ]
                else:
                    for option in params.get("options") or []:
                        if isinstance(option, dict):
                            entry = {
                                "id": str(option.get("id") or ""),
                                "label": str(
                                    option.get("label") or option.get("id") or ""
                                ),
                            }
                            if option.get("description"):
                                entry["description"] = str(option.get("description"))
                            if option.get("default"):
                                entry["default"] = True
                            options.append(entry)
                title = str(params.get("title") or tr("workflow.agent.question_title"))
                text = str(params.get("message") or "")
            self._questions[request_id] = {
                "kind": kind,
                "params": params,
                "operation": operation,
                "options": options,
                "title": title,
            }
            if operation == "user.prompt" and kind in ("text", "form"):
                self._open_choice_prompt(request_id, item)
                self._dock_status = "waiting"
                dock.set_status("waiting")
                changed = True
                continue
            dock.append_event(
                {
                    "type": "question",
                    "id": request_id,
                    "title": title,
                    "text": text,
                    "options": options,
                    "operation": operation,
                    "kind": kind,
                    "min_selected": int(params.get("min_selected", 0) or 0)
                    if kind == "multi"
                    else 0,
                    "max_selected": int(
                        params.get("max_selected", len(options))
                        or len(options)
                    )
                    if kind == "multi"
                    else 1,
                    "allow_custom": params.get("allow_custom", True) is not False,
                }
            )
            self._dock_status = "waiting"
            dock.set_status("waiting")
            changed = True
        if changed:
            self._notify_events()

    def _open_choice_prompt(self, request_id: str, request: dict[str, Any]) -> None:
        if self._prompt_dialog is not None:
            return
        dialog = ChoiceDialog(self._parent)  # type: ignore[arg-type]
        dialog.set_request(request)
        dialog.answer_submitted.connect(
            lambda result, rid=request_id: self._answer_choice_prompt(rid, result)
        )
        dialog.rejected.connect(
            lambda rid=request_id: self._cancel_choice_prompt(rid)
        )
        self._prompt_dialog = dialog
        self._prompt_dialog_request_id = request_id
        dialog.open()

    def _answer_choice_prompt(self, request_id: str, result: dict[str, Any]) -> None:
        question = self._questions.pop(request_id, None) or {}
        service = self._request_service
        if service is not None:
            try:
                service.answer_user_prompt(self._root, request_id, dict(result or {}))
            except Exception:  # noqa: BLE001
                pass
        self._close_prompt_dialog(cancel=False)
        self._append_resolved_question(
            request_id,
            str(question.get("title") or tr("workflow.agent.question_title")),
            self._choice_display_labels(question, result),
        )
        self._sync_after_answer()

    def _choice_display_labels(
        self, question: dict[str, Any], result: dict[str, Any]
    ) -> list[str]:
        kind = str(result.get("kind") or "")
        if kind == "text":
            text = str(result.get("text") or "").strip()
            return [text] if text else []
        if kind == "form":
            values = (
                result.get("values")
                if isinstance(result.get("values"), dict)
                else {}
            )
            params = (
                question.get("params")
                if isinstance(question.get("params"), dict)
                else {}
            )
            fields = (
                params.get("fields")
                if isinstance(params.get("fields"), list)
                else []
            )
            labels: list[str] = []
            for field in fields:
                if not isinstance(field, dict):
                    continue
                field_id = str(field.get("id") or "")
                if field_id not in values:
                    continue
                name = str(field.get("label") or field_id)
                value = values.get(field_id)
                if isinstance(value, bool):
                    text = (
                        tr("workflow.agent.confirm_yes")
                        if value
                        else tr("workflow.agent.confirm_no")
                    )
                elif isinstance(value, list):
                    option_labels = {
                        str(option.get("id") or ""): str(
                            option.get("label") or option.get("id") or ""
                        )
                        for option in (field.get("options") or [])
                        if isinstance(option, dict)
                    }
                    text = ", ".join(
                        option_labels.get(str(item), str(item)) for item in value
                    )
                else:
                    text = str(value)
                labels.append(f"{name}: {text}")
            return labels
        option_labels = {
            str(option.get("id") or ""): str(
                option.get("label") or option.get("id") or ""
            )
            for option in (question.get("options") or [])
            if isinstance(option, dict)
        }
        if kind == "confirm":
            return [
                option_labels.get("confirm_yes", tr("workflow.agent.confirm_yes"))
                if result.get("confirmed")
                else option_labels.get("confirm_no", tr("workflow.agent.confirm_no"))
            ]
        selected = result.get("selected") if isinstance(result.get("selected"), list) else []
        labels = [
            option_labels.get(str(item), str(item))
            for item in selected
            if str(item)
        ]
        custom = str(result.get("custom") or "").strip()
        if custom:
            labels.append(custom)
        return labels

    def _append_resolved_question(
        self,
        question_id: str,
        title: str,
        labels: list[str],
        *,
        cancelled: bool = False,
    ) -> None:
        self._append_event(
            {
                "type": "question",
                "id": str(question_id or ""),
                "title": str(title or tr("workflow.agent.question_title")),
                "resolved": True,
                "cancelled": bool(cancelled),
                "selected": [str(item) for item in labels if str(item)],
            }
        )

    def _resolve_question_card(
        self,
        question_id: str,
        labels: list[str],
        *,
        cancelled: bool = False,
    ) -> None:
        dock = self._dock
        if dock is None:
            return
        try:
            updated = bool(
                dock.resolve_question(question_id, labels, cancelled=cancelled)
            )
        except (RuntimeError, AttributeError):
            self._dock = None
            updated = False
        if updated:
            self._notify_events()

    def _cancel_choice_prompt(self, request_id: str) -> None:
        self._questions.pop(request_id, None)
        service = self._request_service
        if service is not None:
            try:
                service.cancel_user_prompt(self._root, request_id)
            except Exception:  # noqa: BLE001
                pass
        self._close_prompt_dialog(cancel=False)
        self._sync_after_answer()

    def _sync_after_answer(self) -> None:
        dock = self._dock
        if dock is not None:
            if self._busy:
                self._dock_status = "running"
                dock.set_status("running")
            else:
                self._dock_status = "idle"
                dock.set_status("idle")

    def on_option(self, question_id: str, option_id: str) -> None:
        question = self._questions.pop(str(question_id), None)
        if question is None:
            return
        operation = str(question.get("operation") or "user.prompt")
        kind = str(question.get("kind") or "confirm")
        option_labels = {
            str(option.get("id") or ""): str(
                option.get("label") or option.get("id") or ""
            )
            for option in (question.get("options") or [])
            if isinstance(option, dict)
        }
        service = self._request_service
        if operation == "agent.permission":
            result: dict[str, Any] = {
                "kind": "permission",
                "selected": [str(option_id)],
            }
            if service is not None:
                answer = getattr(service, "answer_agent_permission", None)
                try:
                    if callable(answer):
                        answer(self._root, str(question_id), result)
                    else:
                        service.answer_user_prompt(self._root, str(question_id), result)
                except Exception:  # noqa: BLE001 - answer is best-effort
                    pass
        else:
            if kind == "confirm":
                result = {
                    "kind": "confirm",
                    "confirmed": str(option_id) == "confirm_yes",
                }
            elif kind == "multi":
                result = {"kind": "multi", "selected": [str(option_id)]}
            else:
                result = {"kind": "single", "selected": [str(option_id)]}
            if service is not None:
                try:
                    service.answer_user_prompt(
                        self._root, str(question_id), result
                    )
                except Exception:  # noqa: BLE001 - answer is best-effort
                    pass
        selected_label = option_labels.get(str(option_id), str(option_id))
        self._resolve_question_card(str(question_id), [selected_label])
        self._sync_after_answer()

    def on_answer(self, question_id: str, result: dict[str, Any]) -> None:
        """Submit a structured single/multi (optionally custom) answer."""
        question = self._questions.pop(str(question_id), None)
        if question is None:
            return
        payload = dict(result or {})
        operation = str(question.get("operation") or "user.prompt")
        service = self._request_service
        if service is not None:
            try:
                if operation == "agent.permission":
                    answer = getattr(service, "answer_agent_permission", None)
                    if callable(answer):
                        answer(self._root, str(question_id), payload)
                    else:
                        service.answer_user_prompt(self._root, str(question_id), payload)
                else:
                    service.answer_user_prompt(self._root, str(question_id), payload)
            except Exception:  # noqa: BLE001 - answer is best-effort
                pass
        labels = self._choice_display_labels(question, payload)
        self._resolve_question_card(str(question_id), labels)
        self._sync_after_answer()

    # ── final answer ──────────────────────────────────────────────────────
    def _apply_reply(self, text: str) -> None:
        """Apply the final answer and mark the turn complete."""
        if self._reply_received:
            return
        self._reply_received = True
        self._tool_group_id = ""
        self._busy = False
        self._dock_status = "done"
        self._cancel_turn()
        self._finish_progress()
        agent_id = self.agent_id()
        dock = self._dock
        if dock is not None:
            try:
                dock.set_agent_output(self._stream_text or text)
                dock.finish_agent_output()
            except RuntimeError:
                self._dock = None
                dock = None
        if self._persistent_session:
            self._poll_timer.stop()
        else:
            self._end_session()
        if dock is not None:
            try:
                dock.append_event(
                    {
                        "type": "agent",
                        "agent": agent_label(agent_id),
                        "text": text,
                    }
                )
                dock.set_busy(False)
                dock.set_status("done")
            except RuntimeError:
                self._dock = None
        self._notify_events()
        self._notify_turn_finished()

    def _cancel_turn(self) -> None:
        turn = self._turn
        self._turn = None
        if turn is not None:
            try:
                turn.cancel()
            except Exception:  # noqa: BLE001
                pass

    def stop(self, *, silent: bool = False) -> None:
        was_busy = self._busy or bool(self._session_id)
        self._cancel_turn()
        self._tool_group_id = ""
        self._busy = False
        self._dock_status = "idle"
        self._finish_progress()
        self._end_session()
        dock = self._dock
        if dock is not None:
            try:
                if was_busy:
                    dock.set_agent_output(self._stream_text or self._raw_output)
                    dock.finish_agent_output()
                dock.set_busy(False)
                dock.set_status("idle")
                if was_busy and not silent:
                    dock.append_event(
                        {
                            "type": "activity",
                            "icon": "stop_circle",
                            "text": tr("workflow.agent.stopped"),
                        }
                    )
            except RuntimeError:
                pass
        self._notify_events()

    def shutdown(self) -> None:
        self.stop(silent=True)
        self._poll_timer.stop()


__all__ = ["AgentSessionController"]
