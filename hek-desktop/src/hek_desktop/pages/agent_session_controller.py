"""Reusable agent session controller shared by requirement detail and creation pages.

Owns the one-shot agent CLI invocation, streaming dock events, Desktop session
environment (``HEK_DESKTOP_SESSION_ID``/``TOKEN``), inline question cards,
terminal-side prompt dialogs and cleanup. Callers provide prompt construction
and context; this controller never writes requirements or navigates.
"""

from __future__ import annotations

import os
import re
import shutil
from typing import Any, Callable

from PySide6.QtCore import QObject, QTimer

from ..components.lifecycle.agent_dock import AgentDock
from ..components.lifecycle.agent_prompt_dialog import AgentPromptDialog
from ..components.lifecycle.agent_terminal_dialog import AgentTerminalDialog
from ..i18n import tr
from ..services.agent_cli import AGENT_SPECS, agent_argv, agent_label
from ..services.agent_output import extract_final_answer
from ..services.desktop_request_service import DesktopRequestService
from ..services.terminal_prompt import TerminalPrompt, parse_terminal_prompt


class AgentSessionController(QObject):
    def __init__(
        self,
        parent_widget: object,
        dock: AgentDock | None,
        request_service: DesktopRequestService | None = None,
        terminal_session_factory: object | None = None,
        *,
        session_kind: str = "requirement",
        persistent_session: bool = False,
        prompt_builder: Callable[[str], str] | None = None,
        header_title_builder: Callable[[str], str] | None = None,
        activity_detail_provider: Callable[[], str] | None = None,
        on_turn_finished: Callable[[], None] | None = None,
        on_events_changed: Callable[[], None] | None = None,
        event_flusher: Callable[[], None] | None = None,
    ) -> None:
        super().__init__()
        self._parent = parent_widget
        self._dock = dock
        self._request_service = request_service
        self._terminal_session_factory = terminal_session_factory
        self._session_kind = str(session_kind or "requirement")
        self._persistent_session = bool(persistent_session)
        self._prompt_builder = prompt_builder
        self._header_title_builder = header_title_builder
        self._activity_detail_provider = activity_detail_provider
        self._on_turn_finished = on_turn_finished
        self._on_events_changed = on_events_changed
        self._event_flusher = event_flusher
        self._root = ""
        self._workspace_id: str | None = None
        self._session_id = ""
        self._session_env: dict[str, str] = {}
        self._busy = False
        self._terminal_dialog: AgentTerminalDialog | None = None
        self._prompt_dialog: AgentPromptDialog | None = None
        self._terminal_prompt: TerminalPrompt | None = None
        self._terminal_prompt_signature = ""
        self._terminal_prompt_suppressed: set[str] = set()
        self._questions: dict[str, dict[str, Any]] = {}
        self._seen_prompts: set[str] = set()
        self._reply_received = False
        self._seen_replies: set[str] = set()
        self._suppress_finish = False
        self._dock_status = "idle"
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(900)
        self._poll_timer.timeout.connect(self.poll_prompts)
        if dock is not None:
            dock.send_requested.connect(self.send)
            dock.quick_prompt_requested.connect(self.send)
            dock.stop_requested.connect(self.stop)
            dock.terminal_toggle_requested.connect(self.toggle_terminal)
            dock.option_selected.connect(self.on_option)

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
    def prompt_dialog(self) -> AgentPromptDialog | None:
        return self._prompt_dialog

    @property
    def terminal_dialog(self) -> AgentTerminalDialog | None:
        return self._terminal_dialog

    @property
    def terminal_prompt(self) -> TerminalPrompt | None:
        return self._terminal_prompt

    def set_root(self, root: str, workspace_id: str | None = None) -> None:
        self._root = str(root or "")
        self._workspace_id = workspace_id

    def set_prompt_builder(self, builder: Callable[[str], str] | None) -> None:
        self._prompt_builder = builder

    def set_header_title_builder(self, builder: Callable[[str], str] | None) -> None:
        self._header_title_builder = builder

    def set_on_events_changed(self, callback: Callable[[], None] | None) -> None:
        self._on_events_changed = callback

    def set_on_turn_finished(self, callback: Callable[[], None] | None) -> None:
        self._on_turn_finished = callback

    def append_event(self, event: dict[str, Any]) -> None:
        self._append_event(event)

    @property
    def reply_received(self) -> bool:
        return self._reply_received

    # ── agent selection ───────────────────────────────────────────────────
    def agent_id(self) -> str:
        value = ""
        policy = os.path.join(self._root, ".hek", "project", "agent-policy.yaml")
        try:
            with open(policy, encoding="utf-8") as handle:
                text = handle.read()
        except OSError:
            text = ""
        match = re.search(r"^\s*agent\s*:\s*[\"']?([A-Za-z0-9_-]+)", text, re.MULTILINE)
        if match:
            candidate = match.group(1).strip().lower()
            if candidate in AGENT_SPECS:
                return candidate
            if candidate in ("claude-code", "claudecode"):
                return "claude"
            if candidate in ("opencode-cli",):
                return "opencode"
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

    # ── terminal dialog ───────────────────────────────────────────────────
    def _header_title(self, agent_id: str) -> str:
        label = agent_label(agent_id)
        if self._header_title_builder is not None:
            try:
                return str(self._header_title_builder(label))
            except Exception:  # noqa: BLE001
                pass
        return f"{label} · {tr('workflow.agent.title')}"

    def _ensure_terminal(self, agent_id: str) -> AgentTerminalDialog:
        dialog = self._terminal_dialog
        title = self._header_title(agent_id)
        if dialog is None:
            dialog = AgentTerminalDialog(
                self._parent,  # type: ignore[arg-type]
                session_factory=self._terminal_session_factory,
                title=title,
                subtitle=self._root,
                window_title=tr("workflow.agent.terminal_title", agent=agent_label(agent_id)),
            )
            try:
                dialog.panel.process_finished.connect(self.on_process_finished)
                dialog.panel.terminal.output_received.connect(self.on_output_received)
            except AttributeError:
                pass
            self._terminal_dialog = dialog
        else:
            dialog.panel.set_header(title, self._root)
            dialog.setWindowTitle(tr("workflow.agent.terminal_title", agent=agent_label(agent_id)))
        return dialog

    def toggle_terminal(self) -> None:
        dialog = self._terminal_dialog
        if dialog is None:
            dialog = self._ensure_terminal(self.agent_id())
        if dialog.isVisible():
            dialog.hide()
        else:
            dialog.show()
            dialog.raise_()
            dialog.activateWindow()

    # ── Desktop session ───────────────────────────────────────────────────
    def _create_session_env(self) -> dict[str, str] | None:
        service = self._request_service
        if service is None:
            return None
        try:
            record = service.create_session(
                self._root, kind=self._session_kind, workspace_id=self._workspace_id
            )
        except Exception:  # noqa: BLE001 - optional session channel
            record = {}
        if not isinstance(record, dict):
            return None
        session_id = str(record.get("session_id") or "")
        if not session_id:
            return None
        self._session_id = session_id
        env = record.get("env") if isinstance(record.get("env"), dict) else {}
        self._session_env = {str(key): str(value) for key, value in env.items()}
        self._questions.clear()
        self._seen_prompts.clear()
        self._reply_received = False
        self._seen_replies.clear()
        merged = dict(os.environ)
        merged.update(self._session_env)
        return merged

    def _ensure_session_env(self) -> dict[str, str] | None:
        if self._persistent_session and self._session_id and self._session_env:
            merged = dict(os.environ)
            merged.update(self._session_env)
            return merged
        return self._create_session_env()

    def _pause_runtime(self) -> None:
        self._poll_timer.stop()
        self._prompt_dialog = self._dispose_prompt_dialog()
        self._terminal_prompt = None
        self._terminal_prompt_signature = ""
        self._terminal_prompt_suppressed.clear()

    def _end_session(self) -> None:
        self._pause_runtime()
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
    def send(self, text: str) -> None:
        message = str(text or "").strip()
        if not message or not self._root or self._busy:
            return
        dock = self._dock
        if dock is not None:
            try:
                dock.append_event({"type": "user", "text": message})
            except RuntimeError:
                self._dock = None
                dock = None
            self._notify_events()
        agent_id = self.agent_id()
        spec = AGENT_SPECS.get(agent_id)
        command = spec[0] if spec else agent_id
        if not shutil.which(command):
            if dock is not None:
                dock.set_busy(False)
                dock.set_status("error")
                dock.append_event(
                    {
                        "type": "error",
                        "text": tr("workflow.agent.cli_missing", command=command),
                    }
                )
            self._dock_status = "error"
            self._notify_events()
            return
        prompt = message
        if self._prompt_builder is not None:
            try:
                prompt = str(self._prompt_builder(message) or message)
            except Exception:  # noqa: BLE001
                prompt = message
        argv = agent_argv(agent_id, prompt, self._root)
        if not argv:
            if dock is not None:
                dock.set_status("error")
                dock.append_event(
                    {"type": "error", "text": tr("workflow.agent.cli_missing", command=command)}
                )
            self._dock_status = "error"
            self._notify_events()
            return
        dialog = self._ensure_terminal(agent_id)
        if not self._persistent_session:
            self._end_session()
        self._reply_received = False
        self._seen_replies.clear()
        env = self._ensure_session_env()
        if dock is not None:
            dock.start_agent_output(agent_label(agent_id))
        try:
            started = dialog.panel.start(
                argv,
                self._root,
                env=env,
                title=self._header_title(agent_id),
                subtitle=self._root,
            )
        except Exception as exc:  # noqa: BLE001 - surface terminal start failure in the dock
            started = False
            if dock is not None:
                dock.append_event({"type": "error", "text": str(exc)})
        if not started:
            self._end_session()
            if dock is not None:
                dock.finish_agent_output()
                dock.set_busy(False)
                dock.set_status("error")
                if not dock.events or dock.events[-1].get("type") != "error":
                    dock.append_event(
                        {"type": "error", "text": tr("workflow.agent.cli_missing", command=command)}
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

    def poll_prompts(self) -> None:
        service = self._request_service
        session_id = self._session_id
        dock = self._dock
        if service is None or not session_id or dock is None:
            return
        try:
            prompts = service.list_user_prompts(
                self._root, session_id=session_id, status="pending"
            )
        except Exception:  # noqa: BLE001 - prompt polling is best-effort
            return
        changed = False
        for item in prompts if isinstance(prompts, list) else []:
            if not isinstance(item, dict) or item.get("operation") != "user.prompt":
                continue
            request_id = str(item.get("request_id") or "")
            if not request_id or request_id in self._seen_prompts:
                continue
            self._seen_prompts.add(request_id)
            params = item.get("params") if isinstance(item.get("params"), dict) else {}
            kind = str(params.get("kind") or "confirm")
            options: list[dict[str, str]] = []
            if kind == "confirm":
                options = [
                    {"id": "confirm_yes", "label": tr("workflow.agent.confirm_yes")},
                    {"id": "confirm_no", "label": tr("workflow.agent.confirm_no")},
                ]
            else:
                for option in params.get("options") or []:
                    if isinstance(option, dict):
                        options.append(
                            {
                                "id": str(option.get("id") or ""),
                                "label": str(option.get("label") or option.get("id") or ""),
                            }
                        )
            self._questions[request_id] = {"kind": kind, "params": params}
            dock.append_event(
                {
                    "type": "question",
                    "id": request_id,
                    "title": str(params.get("title") or tr("workflow.agent.question_title")),
                    "text": str(params.get("message") or ""),
                    "options": options,
                }
            )
            self._dock_status = "waiting"
            dock.set_status("waiting")
            changed = True
        if changed:
            self._notify_events()

    def on_option(self, question_id: str, option_id: str) -> None:
        question = self._questions.pop(str(question_id), None)
        kind = str((question or {}).get("kind") or "confirm")
        if kind == "confirm":
            result: dict[str, Any] = {
                "kind": "confirm",
                "confirmed": str(option_id) == "confirm_yes",
            }
        elif kind == "multi":
            result = {"kind": "multi", "selected": [str(option_id)]}
        else:
            result = {"kind": "single", "selected": [str(option_id)]}
        service = self._request_service
        if service is not None:
            try:
                service.answer_user_prompt(self._root, str(question_id), result)
            except Exception:  # noqa: BLE001 - answer is best-effort
                pass
        self._append_event(
            {
                "type": "activity",
                "icon": "done_all",
                "text": tr("workflow.agent.question_answered"),
                "detail": str(option_id),
            }
        )
        dock = self._dock
        if dock is not None:
            if self._busy:
                self._dock_status = "running"
                dock.set_status("running")
            else:
                self._dock_status = "idle"
                dock.set_status("idle")

    # ── terminal-side interactive prompts ─────────────────────────────────
    def _dispose_prompt_dialog(self) -> AgentPromptDialog | None:
        dialog = self._prompt_dialog
        self._prompt_dialog = None
        if dialog is None:
            return None
        try:
            dialog.blockSignals(True)
            dialog.reject()
            dialog.blockSignals(False)
            dialog.deleteLater()
        except RuntimeError:
            pass
        return None

    def _prompt_option_label(self, option: Any) -> str:
        key = str(getattr(option, "label_key", "") or "")
        if key:
            return tr(key)
        return str(getattr(option, "label", "") or "")

    def _set_waiting_status(self, waiting: bool) -> None:
        dock = self._dock
        if dock is None or not self._busy:
            return
        if waiting:
            self._dock_status = "waiting"
            dock.set_status("waiting")
        elif not self._questions:
            self._dock_status = "running"
            dock.set_status("running")

    def _write_terminal_input(self, text: str) -> bool:
        dialog = self._terminal_dialog
        if dialog is None or not text:
            return False
        try:
            terminal = dialog.panel.terminal
            if not terminal.running:
                return False
            terminal.write_input(text.encode("utf-8"))
            return True
        except (AttributeError, RuntimeError):
            return False

    def sync_terminal_prompt(self) -> None:
        dialog = self._terminal_dialog
        if dialog is None or not self._busy:
            self._prompt_dialog = self._dispose_prompt_dialog()
            self._terminal_prompt = None
            self._terminal_prompt_signature = ""
            self._terminal_prompt_suppressed.clear()
            return
        try:
            terminal = dialog.panel.terminal
            if not terminal.running:
                screen_text = ""
            else:
                screen_text = terminal.screen_text()
        except (AttributeError, RuntimeError):
            return
        prompt = parse_terminal_prompt(screen_text, agent=self.agent_id())
        if prompt is None:
            self._prompt_dialog = self._dispose_prompt_dialog()
            self._terminal_prompt = None
            self._terminal_prompt_signature = ""
            self._terminal_prompt_suppressed.clear()
            self._set_waiting_status(bool(self._questions))
            return
        signature = prompt.signature
        if signature != self._terminal_prompt_signature:
            self._terminal_prompt = prompt
            self._terminal_prompt_signature = signature
            self._prompt_dialog = self._dispose_prompt_dialog()
        self._set_waiting_status(True)
        if signature in self._terminal_prompt_suppressed:
            return
        if self._prompt_dialog is not None:
            return
        agent_id = self.agent_id()
        prompt_dialog = AgentPromptDialog(self._parent)  # type: ignore[arg-type]
        prompt_dialog.set_prompt(
            prompt.to_dict(),
            agent_name=agent_label(agent_id),
            agent_id=agent_id,
        )
        prompt_dialog.option_selected.connect(self._on_terminal_option)
        prompt_dialog.terminal_requested.connect(self._on_terminal_prompt_terminal_requested)
        prompt_dialog.rejected.connect(self._on_terminal_prompt_rejected)
        self._prompt_dialog = prompt_dialog
        try:
            prompt_dialog.open()
        except RuntimeError:
            self._prompt_dialog = None

    def _on_terminal_option(self, option_id: str) -> None:
        prompt = self._terminal_prompt
        if prompt is None:
            return
        option = next(
            (item for item in prompt.options if item.id == str(option_id)), None
        )
        if option is None:
            return
        self._write_terminal_input(option.input_text)
        self._terminal_prompt_suppressed.add(prompt.signature)
        self._prompt_dialog = self._dispose_prompt_dialog()
        self._append_event(
            {
                "type": "activity",
                "icon": "done_all",
                "text": tr("workflow.agent.terminal_prompt_answered"),
                "detail": self._prompt_option_label(option),
            }
        )
        dock = self._dock
        if dock is not None and self._busy:
            self._dock_status = "running"
            dock.set_status("running")

    def _on_terminal_prompt_rejected(self) -> None:
        prompt = self._terminal_prompt
        if prompt is not None:
            self._terminal_prompt_suppressed.add(prompt.signature)
        dialog = self._prompt_dialog
        self._prompt_dialog = None
        if dialog is not None:
            try:
                dialog.deleteLater()
            except RuntimeError:
                pass

    def _on_terminal_prompt_terminal_requested(self) -> None:
        prompt = self._terminal_prompt
        if prompt is not None:
            self._terminal_prompt_suppressed.add(prompt.signature)
        self._prompt_dialog = self._dispose_prompt_dialog()
        self.toggle_terminal()
        terminal_dialog = self._terminal_dialog
        if terminal_dialog is not None:
            try:
                terminal_dialog.panel.terminal.setFocus()
            except (AttributeError, RuntimeError):
                pass

    # ── MCP-synced agent replies ──────────────────────────────────────────
    def handle_event(self, event: dict[str, Any]) -> bool:
        """Handle a project event; returns True when it was an agent reply."""
        if not isinstance(event, dict) or event.get("type") != "agent.reply":
            return False
        raw_root = str(event.get("project_root") or "")
        if not raw_root or not self._root:
            return False
        try:
            event_root = os.path.normcase(os.path.realpath(raw_root))
            active_root = os.path.normcase(os.path.realpath(self._root))
        except OSError:
            return False
        if event_root != active_root:
            return False
        data = event.get("data")
        if not isinstance(data, dict):
            return False
        session_id = str(data.get("session_id") or "")
        if not session_id or session_id != self._session_id:
            return False
        reply_id = str(data.get("reply_id") or event.get("at") or "")
        if reply_id and reply_id in self._seen_replies:
            return False
        text = str(data.get("text") or "").strip()
        if not text:
            return False
        if reply_id:
            self._seen_replies.add(reply_id)
        self._apply_reply(text)
        return True

    def _apply_reply(self, text: str) -> None:
        """Apply the MCP-synced final answer and mark the turn complete."""
        self._reply_received = True
        self._busy = False
        self._dock_status = "done"
        agent_id = self.agent_id()
        dock = self._dock
        if dock is not None:
            try:
                dock.set_agent_output(self.output_text())
                dock.finish_agent_output()
            except RuntimeError:
                self._dock = None
                dock = None
        self._prompt_dialog = self._dispose_prompt_dialog()
        self._terminal_prompt = None
        self._terminal_prompt_signature = ""
        self._terminal_prompt_suppressed.clear()
        dialog = self._terminal_dialog
        if dialog is not None:
            self._suppress_finish = True
            try:
                dialog.panel.stop()
            except Exception:  # noqa: BLE001 - cleanup is best-effort
                pass
            finally:
                self._suppress_finish = False
        if self._persistent_session:
            self._pause_runtime()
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
        if self._on_turn_finished is not None:
            try:
                self._on_turn_finished()
            except Exception:  # noqa: BLE001
                pass

    def output_text(self) -> str:
        dialog = self._terminal_dialog
        if dialog is None:
            return ""
        try:
            return str(dialog.panel.terminal.transcript_text(max_lines=30))
        except (AttributeError, RuntimeError):
            return ""

    def on_output_received(self, _payload: object = None) -> None:
        dock = self._dock
        if dock is not None:
            try:
                dock.set_agent_output(self.output_text())
            except RuntimeError:
                self._dock = None
        self.sync_terminal_prompt()

    def final_answer_text(self) -> str:
        dialog = self._terminal_dialog
        if dialog is None:
            return ""
        try:
            transcript = str(dialog.panel.terminal.transcript_text(max_lines=240))
        except (AttributeError, RuntimeError):
            return ""
        return extract_final_answer(transcript)

    def on_process_finished(self) -> None:
        if self._suppress_finish:
            return
        if self._busy and self._session_id and self._event_flusher is not None:
            try:
                self._event_flusher()
            except Exception:  # noqa: BLE001 - event flush is best-effort
                pass
            if self._reply_received:
                return
        if self._reply_received:
            return
        self._busy = False
        self._dock_status = "done"
        final_answer = self.final_answer_text()
        agent_name = agent_label(self.agent_id())
        if self._persistent_session:
            self._pause_runtime()
        else:
            self._end_session()
        dock = self._dock
        if dock is not None:
            try:
                dock.set_agent_output(self.output_text())
                dock.finish_agent_output()
                if final_answer:
                    dock.append_event(
                        {
                            "type": "agent",
                            "agent": agent_name,
                            "text": final_answer,
                        }
                    )
                dock.set_busy(False)
                dock.set_status("done")
                dock.append_event(
                    {
                        "type": "activity",
                        "icon": "task_alt",
                        "text": tr("workflow.agent.session_finished"),
                    }
                )
            except RuntimeError:
                self._dock = None
        self._notify_events()
        if self._on_turn_finished is not None:
            try:
                self._on_turn_finished()
            except Exception:  # noqa: BLE001
                pass

    def stop(self, *, silent: bool = False) -> None:
        was_busy = self._busy or bool(self._session_id)
        dialog = self._terminal_dialog
        if dialog is not None:
            try:
                dialog.panel.stop()
            except Exception:  # noqa: BLE001 - cleanup is best-effort
                pass
        self._busy = False
        self._dock_status = "idle"
        self._end_session()
        dock = self._dock
        if dock is not None:
            try:
                if was_busy:
                    dock.set_agent_output(self.output_text())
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
        self._prompt_dialog = self._dispose_prompt_dialog()
        self._terminal_prompt = None
        self._terminal_prompt_signature = ""
        self._terminal_prompt_suppressed.clear()
        dialog = self._terminal_dialog
        if dialog is not None and getattr(dialog, "panel", None) is not None:
            try:
                dialog.panel.stop()
            except Exception:  # noqa: BLE001
                pass
            try:
                dialog.hide()
            except RuntimeError:
                pass
        self._terminal_dialog = None


__all__ = ["AgentSessionController"]
