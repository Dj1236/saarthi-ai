"""Run state machine (SPEC FR-JOB-1).

Stages only move forward (a stage may be skipped: M2 has no language or entity stage),
any active stage may end in a terminal state, and an active run may go back to
``queued`` only for a retry or restart recovery.
"""

from __future__ import annotations

from app.enums import RunStatus

STAGES: tuple[RunStatus, ...] = (
    RunStatus.QUEUED,
    RunStatus.VALIDATING,
    RunStatus.PARSING,
    RunStatus.OCR_PROCESSING,
    RunStatus.NORMALIZING,
    RunStatus.DETECTING_LANGUAGE,
    RunStatus.EXTRACTING_ENTITIES,
)
TERMINAL: frozenset[RunStatus] = frozenset(
    {RunStatus.COMPLETED, RunStatus.PARTIALLY_COMPLETED, RunStatus.FAILED, RunStatus.CANCELLED}
)
ACTIVE: frozenset[RunStatus] = frozenset(STAGES[1:])


class IllegalTransitionError(Exception):
    def __init__(self, current: RunStatus, target: RunStatus) -> None:
        super().__init__(f"illegal run transition {current} -> {target}")
        self.current = current
        self.target = target


def _allowed(current: RunStatus) -> frozenset[RunStatus]:
    if current in TERMINAL:
        return frozenset()
    later = STAGES[STAGES.index(current) + 1 :]
    if current is RunStatus.QUEUED:
        # A queued run is either claimed (validating) or cancelled before it starts.
        return frozenset({RunStatus.VALIDATING, RunStatus.CANCELLED, RunStatus.FAILED})
    return frozenset(later) | TERMINAL | {RunStatus.QUEUED}


TRANSITIONS: dict[RunStatus, frozenset[RunStatus]] = {s: _allowed(s) for s in RunStatus}


def check_transition(current: RunStatus, target: RunStatus) -> None:
    if target not in TRANSITIONS[current]:
        raise IllegalTransitionError(current, target)
