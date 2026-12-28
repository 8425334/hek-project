"""Desktop-side adapter for Core workspace membership plans (add member).

Membership changes follow Core's Plan -> Confirm -> Apply path:
``add_member_plan`` validates the project (routing uninitialized projects to
onboarding first), produces a bound plan id, and ``apply_member_plan`` applies
the identity update and refreshes the workspace binding/briefs.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any


class MembershipServiceError(RuntimeError):
    """HEK Core membership service is unavailable."""


class MembershipService:
    def __init__(self, core: Any | None = None) -> None:
        self._core = core

    def _load(self) -> Any:
        if self._core is not None:
            return self._core
        try:
            from hek_core.engine.federation import membership as membership_mod  # type: ignore[import-not-found]
        except Exception as exc:  # noqa: BLE001 - surface as domain error
            raise MembershipServiceError(
                f"HEK Core membership service is not available: {exc}"
            ) from exc
        self._core = membership_mod
        return membership_mod

    def plan_add(
        self,
        workspace_id: str,
        member_path: str | Path,
        *,
        primary: bool | None = None,
        unit_id: str | None = None,
        unit_kind: str | None = None,
    ) -> dict[str, Any]:
        return dict(
            self._load().add_member_plan(
                workspace_id,
                str(member_path),
                primary=primary,
                unit_id=unit_id,
                unit_kind=unit_kind,
            )
        )

    def apply_add(
        self,
        workspace_id: str,
        member_path: str | Path,
        plan_id: str,
    ) -> dict[str, Any]:
        return dict(
            self._load().apply_member_plan(
                workspace_id, str(member_path), plan_id
            )
        )

    def plan_set_primary(
        self,
        workspace_id: str,
        new_primary_unit_id: str,
    ) -> dict[str, Any]:
        return dict(
            self._load().set_primary_plan(
                str(workspace_id), str(new_primary_unit_id)
            )
        )

    def apply_set_primary(
        self,
        workspace_id: str,
        plan_id: str,
    ) -> dict[str, Any]:
        return dict(
            self._load().set_primary_apply(str(workspace_id), str(plan_id))
        )

    def plan_remove_member(
        self,
        workspace_id: str,
        unit_id: str,
        *,
        new_primary_unit_id: str | None = None,
    ) -> dict[str, Any]:
        return dict(
            self._load().remove_member_plan(
                str(workspace_id),
                str(unit_id),
                new_primary_unit_id=new_primary_unit_id,
            )
        )

    def apply_remove_member(
        self,
        workspace_id: str,
        plan_id: str,
    ) -> dict[str, Any]:
        return dict(
            self._load().apply_remove_member(str(workspace_id), str(plan_id))
        )


__all__ = ["MembershipService", "MembershipServiceError"]
