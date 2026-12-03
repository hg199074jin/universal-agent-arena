"""Canonical state machines (ADR-002, T16).

Run / Attempt / DeliveryVersion / BlindState transitions are frozen in
docs/validation/program/state-machines.md. Illegal edges raise StateError;
the API layer maps that to 409 STATE_CONFLICT. Legacy manifest states remain
compatibility views and are not validated here.
"""
from __future__ import annotations

RUN_STATES = {
    "CREATED",
    "PREFLIGHT",
    "INPUT_FROZEN",
    "QUEUED",
    "RUNNING",
    "CANDIDATES_FROZEN",
    "VERIFYING",
    "JUDGING",
    "VERDICT_FROZEN",
    "COMPLETED",
    "BLOCKED",
    "FAILED",
    "CANCELLED",
    "INTERRUPTED",
}
RUN_TERMINAL = {"COMPLETED", "BLOCKED", "FAILED", "CANCELLED", "INTERRUPTED"}
RUN_ACTIVE = RUN_STATES - RUN_TERMINAL

RUN_TRANSITIONS: dict[str, set[str]] = {
    "CREATED": {"PREFLIGHT", "BLOCKED"},
    "PREFLIGHT": {"INPUT_FROZEN", "BLOCKED"},
    "INPUT_FROZEN": {"QUEUED", "BLOCKED"},
    "QUEUED": {"RUNNING", "BLOCKED", "FAILED", "CANCELLED", "INTERRUPTED"},
    "RUNNING": {"CANDIDATES_FROZEN", "BLOCKED", "FAILED", "CANCELLED", "INTERRUPTED"},
    "CANDIDATES_FROZEN": {"VERIFYING", "BLOCKED", "FAILED", "INTERRUPTED"},
    "VERIFYING": {"JUDGING", "FAILED", "BLOCKED", "INTERRUPTED"},
    "JUDGING": {"VERDICT_FROZEN", "FAILED", "BLOCKED", "INTERRUPTED"},
    "VERDICT_FROZEN": {"COMPLETED", "BLOCKED", "FAILED", "INTERRUPTED"},
    "COMPLETED": set(),
    "BLOCKED": {"INTERRUPTED"},
    "FAILED": set(),
    "CANCELLED": set(),
    "INTERRUPTED": set(),
}

ATTEMPT_STATES = {
    "PENDING",
    "STARTING",
    "RUNNING",
    "SUCCEEDED",
    "FAILED",
    "BLOCKED",
    "TIMEOUT",
    "CANCELLED",
    "INTERRUPTED",
}
ATTEMPT_TERMINAL = {"SUCCEEDED", "FAILED", "BLOCKED", "TIMEOUT", "CANCELLED", "INTERRUPTED"}
ATTEMPT_TRANSITIONS: dict[str, set[str]] = {
    "PENDING": {"STARTING", "CANCELLED", "BLOCKED"},
    "STARTING": {"RUNNING", "FAILED", "BLOCKED", "TIMEOUT", "CANCELLED", "INTERRUPTED"},
    "RUNNING": {"SUCCEEDED", "FAILED", "BLOCKED", "TIMEOUT", "CANCELLED", "INTERRUPTED"},
    "SUCCEEDED": set(),
    "FAILED": set(),
    "BLOCKED": set(),
    "TIMEOUT": set(),
    "CANCELLED": set(),
    "INTERRUPTED": set(),
}

DELIVERY_STATES = {
    "DRAFT",
    "SYNTHESIZING",
    "VALIDATING",
    "READY",
    "AWAITING_APPROVAL",
    "DELIVERED",
    "BLOCKED",
    "FAILED",
    "CANCELLED",
}
DELIVERY_TERMINAL = {"DELIVERED", "BLOCKED", "FAILED", "CANCELLED"}
DELIVERY_TRANSITIONS: dict[str, set[str]] = {
    "DRAFT": {"SYNTHESIZING", "VALIDATING", "BLOCKED", "FAILED", "CANCELLED"},
    "SYNTHESIZING": {"VALIDATING", "BLOCKED", "FAILED", "CANCELLED"},
    "VALIDATING": {"READY", "BLOCKED", "FAILED", "CANCELLED"},
    "READY": {"AWAITING_APPROVAL", "DELIVERED", "BLOCKED", "FAILED", "CANCELLED"},
    "AWAITING_APPROVAL": {"DELIVERED", "BLOCKED", "FAILED", "CANCELLED"},
    "DELIVERED": set(),
    "BLOCKED": set(),
    "FAILED": set(),
    "CANCELLED": set(),
}

BLIND_TRANSITIONS: dict[str, set[str]] = {
    "SEALED": {"REVEALED", "COMPROMISED"},
    "REVEALED": set(),
    "COMPROMISED": set(),
}


class StateError(ValueError):
    def __init__(self, machine: str, from_state: str, to_state: str):
        super().__init__(f"illegal {machine} transition: {from_state} -> {to_state}")
        self.machine = machine
        self.from_state = from_state
        self.to_state = to_state


def _validate(machine: str, transitions: dict[str, set[str]], from_state: str, to_state: str) -> None:
    if from_state not in transitions:
        raise StateError(machine, from_state, to_state)
    if to_state not in transitions[from_state]:
        raise StateError(machine, from_state, to_state)


def validate_run_transition(from_state: str, to_state: str) -> None:
    _validate("run", RUN_TRANSITIONS, from_state, to_state)


def validate_attempt_transition(from_state: str, to_state: str) -> None:
    _validate("attempt", ATTEMPT_TRANSITIONS, from_state, to_state)


def validate_delivery_transition(from_state: str, to_state: str) -> None:
    _validate("delivery", DELIVERY_TRANSITIONS, from_state, to_state)


def validate_blind_transition(from_state: str, to_state: str) -> None:
    _validate("blind", BLIND_TRANSITIONS, from_state, to_state)


def is_run_terminal(state: str) -> bool:
    return state in RUN_TERMINAL


def is_attempt_terminal(state: str) -> bool:
    return state in ATTEMPT_TERMINAL
