"""Desktop adapter for the HEK Core advisory knowledge base.

Read-only access for UI surfaces.  The service is scope-aware so the Settings
page can show the global store today and workspace/project knowledge can reuse
the same service, controller and section component later.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any


class KnowledgeServiceError(RuntimeError):
    """HEK Core knowledge engine is unavailable or the scope is invalid."""


class KnowledgeService:
    def __init__(self, core: Any | None = None) -> None:
        self._core = core

    def _load(self) -> Any:
        if self._core is not None:
            return self._core
        try:
            import importlib

            knowledge_mod = importlib.import_module("hek_core.engine.knowledge")
            config_mod = importlib.import_module("hek_core.config")
        except Exception as exc:  # noqa: BLE001 - surface as domain error
            raise KnowledgeServiceError(
                f"HEK Core knowledge service is not available: {exc}"
            ) from exc
        self._core = SimpleNamespace(
            list_knowledge=knowledge_mod.list_knowledge,
            get_knowledge=knowledge_mod.get_knowledge,
            save_knowledge=getattr(knowledge_mod, "save_knowledge", None),
            global_dir=config_mod.global_dir,
            GLOBAL_KNOWLEDGE_DIR=knowledge_mod.GLOBAL_KNOWLEDGE_DIR,
            KNOWLEDGE_REL=knowledge_mod.KNOWLEDGE_REL,
        )
        return self._core

    @staticmethod
    def normalize_scope(scope: str | None) -> str:
        value = str(scope or "global").strip().lower()
        if value == "workspace":
            return "project"
        if value not in ("global", "project"):
            raise KnowledgeServiceError(
                f"unsupported knowledge scope: {scope!r}"
            )
        return value

    def source_path(self, *, scope: str = "global", project_root: str = "") -> str:
        core = self._load()
        normalized = self.normalize_scope(scope)
        if normalized == "project":
            if not str(project_root or "").strip():
                raise KnowledgeServiceError(
                    "project_root is required for project knowledge"
                )
            return str(Path(project_root) / str(core.KNOWLEDGE_REL))
        return str(Path(core.global_dir()) / str(core.GLOBAL_KNOWLEDGE_DIR))

    def list_entries(
        self,
        *,
        scope: str = "global",
        project_root: str = "",
        status: str | None = None,
        kinds: list[str] | tuple[str, ...] | None = None,
    ) -> dict[str, Any]:
        core = self._load()
        normalized = self.normalize_scope(scope)
        if normalized == "project":
            if not str(project_root or "").strip():
                raise KnowledgeServiceError(
                    "project_root is required for project knowledge"
                )
            root = Path(project_root)
            result = core.list_knowledge(
                root,
                include_global=False,
                status=status,
                kinds=list(kinds) if kinds else None,
                scope="project",
            )
        else:
            # The Core API expects a project root argument even for the global
            # store; the global scope ignores it when resolving the directory.
            root = Path(project_root) if str(project_root or "").strip() else Path.home()
            result = core.list_knowledge(
                root,
                include_global=True,
                status=status,
                kinds=list(kinds) if kinds else None,
                scope="global",
            )
        return dict(result) if isinstance(result, dict) else {
            "status": "blocked",
            "ok": False,
            "errors": ["invalid knowledge list response"],
        }

    def get_entry(
        self,
        entry_id: str,
        *,
        scope: str = "global",
        project_root: str = "",
    ) -> dict[str, Any]:
        core = self._load()
        normalized = self.normalize_scope(scope)
        value = str(entry_id or "").strip()
        if normalized == "project":
            if not str(project_root or "").strip():
                raise KnowledgeServiceError(
                    "project_root is required for project knowledge"
                )
            root = Path(project_root)
            result = core.get_knowledge(
                root, value, scope="project", include_global=False
            )
        else:
            root = Path(project_root) if str(project_root or "").strip() else Path.home()
            result = core.get_knowledge(
                root, value, scope="global", include_global=True
            )
        return dict(result) if isinstance(result, dict) else {
            "status": "blocked",
            "ok": False,
            "errors": ["invalid knowledge entry response"],
        }

    def save_entry(
        self,
        *,
        scope: str = "global",
        project_root: str = "",
        entry_id: str,
        title: str,
        kind: str,
        status: str,
        content: str,
        tags: list[str] | tuple[str, ...] | None = None,
        paths: list[str] | tuple[str, ...] | None = None,
        source: str = "",
        overwrite: bool = False,
        confirm: bool = True,
    ) -> dict[str, Any]:
        core = self._load()
        save = getattr(core, "save_knowledge", None)
        if not callable(save):
            raise KnowledgeServiceError(
                "HEK Core knowledge service does not support entry saving"
            )
        normalized = self.normalize_scope(scope)
        if normalized == "project":
            if not str(project_root or "").strip():
                raise KnowledgeServiceError(
                    "project_root is required for project knowledge"
                )
            root = Path(project_root)
        else:
            root = Path(project_root) if str(project_root or "").strip() else Path.home()
        result = save(
            root,
            scope=normalized,
            id=str(entry_id or ""),
            title=str(title or ""),
            kind=str(kind or ""),
            status=str(status or ""),
            content=str(content or ""),
            tags=list(tags or []),
            paths=list(paths or []),
            source=str(source or ""),
            overwrite=bool(overwrite),
            confirm=bool(confirm),
        )
        return dict(result) if isinstance(result, dict) else {
            "status": "blocked",
            "ok": False,
            "errors": ["invalid knowledge save response"],
        }


__all__ = ["KnowledgeService", "KnowledgeServiceError"]
