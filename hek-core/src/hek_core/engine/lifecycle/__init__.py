"""Change lifecycle validation: gate evidence, approval checks and coordinator rules."""

from .checks import check_gate_evidence, check_phase

__all__ = ["check_gate_evidence", "check_phase"]
