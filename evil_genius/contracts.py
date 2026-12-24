"""Shared stdlib-only contracts; copied unchanged into the Live script package."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field, fields, is_dataclass
from typing import Any

PROTOCOL_VERSION = 3
SUPPORTED_LIVE = "12.4.x"  # Display label; use supported_live() to test a version.
NEG_INF = "-inf"  # JSON-safe, distinct from unavailable (None).


def supported_live(version) -> bool:
    """Accept stable 12.4 releases only; betas carry a suffix such as 12.4.25b4."""
    return isinstance(version, str) and re.fullmatch(r"12\.4\.[0-9]+", version) is not None


@dataclass(frozen=True)
class TargetRef:
    session_id: str
    track_id: str


@dataclass
class ControlState:
    raw: Any = None
    value: Any = None
    unit: str = ""
    minimum: Any = None
    maximum: Any = None
    available: bool | None = None
    enabled: bool | None = None
    automation: str = "unknown"  # none, playing, overridden, nonautomatable, unknown
    reason: str = ""
    tolerance: float = 0.0
    finite_floor: float | None = None  # Exclusive finite floor; -inf remains a distinct value.


@dataclass
class TrackState:
    ref: TargetRef
    name: str
    kind: str  # audio, midi, group, return, master
    hierarchy: list[str] = field(default_factory=list)
    controls: dict[str, ControlState] = field(default_factory=dict)
    pan_mode: str | None = None  # stereo, split, or unknown
    eligible: bool = False


@dataclass
class LiveSnapshot:
    instance_id: str
    session_id: str
    live_version: str
    python_version: str = ""
    ready: bool = False
    reasons: list[str] = field(default_factory=list)
    tracks: list[TrackState] = field(default_factory=list)
    tempo: ControlState = field(default_factory=ControlState)
    playing: bool | None = None
    song_time: float | None = None
    recording: bool | None = None
    tempo_governed: bool | None = None
    transport_governed: bool | None = None
    capabilities: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Command:
    request_id: str
    session_id: str
    operation: str  # play, stop, restart, volume, pan, tempo, mute, solo, undo
    target: TargetRef | None = None
    mode: str | None = None  # absolute, relative, qualitative; additive/exclusive for solo
    amount: Any = None  # finite numeric or NEG_INF (absolute volume only)
    unit: str | None = None  # dB, pan_points, BPM
    direction: str | None = None  # increase, decrease
    magnitude: str | None = None  # slight, default, large
    enabled: bool | None = None  # mute or solo flag


@dataclass
class Change:
    target: TargetRef | None
    control: str  # volume, pan, mute, solo, tempo, playing, song_time
    before: Any
    after: Any
    unit: str
    before_raw: Any = None
    after_raw: Any = None


@dataclass
class UndoValue:
    target: TargetRef | None
    control: str
    raw: Any


@dataclass
class UndoRecord:
    session_id: str
    request_id: str
    values: list[UndoValue]


@dataclass
class ExecutionResult:
    request_id: str
    session_id: str
    outcome: str  # applied, no_change, rejected, unverified
    reason: str
    operation: str = ""
    target: TargetRef | None = None
    changes: list[Change] = field(default_factory=list)
    partial_effects: list[Change] = field(default_factory=list)
    remaining_solos: list[str] = field(default_factory=list)
    undo_record: UndoRecord | None = None
    snapshot: LiveSnapshot | None = None
    needs_absolute: bool = False
    reconciled: bool = False  # Known outcome/current state, even after a failed partial action.


@dataclass
class PlannedWrite:
    target: TargetRef | None
    control: str
    value: Any
    unit: str
    raw: bool = False


@dataclass
class MutationPlan:
    command: Command
    writes: list[PlannedWrite] = field(default_factory=list)
    preserve: list[UndoValue] = field(default_factory=list)
    reason: str = ""
    rejected: bool = False
    needs_absolute: bool = False
    undo_eligible: bool = False


@dataclass
class Choice:
    label: str
    command: Command | None = None
    request: str | None = None
    target: TargetRef | None = None


@dataclass
class Interpretation:
    outcome: str  # command, clarification, rejected
    reason: str
    command: Command | None = None
    choices: list[Choice] = field(default_factory=list)
    model: str = ""
    confidence: float | None = None
    elapsed: float = 0.0


_TYPES = {
    c.__name__: c
    for c in (
        TargetRef,
        ControlState,
        TrackState,
        LiveSnapshot,
        Command,
        Change,
        UndoValue,
        UndoRecord,
        ExecutionResult,
        PlannedWrite,
        MutationPlan,
        Choice,
        Interpretation,
    )
}


def to_wire(value):
    if is_dataclass(value):
        return {
            "_type": type(value).__name__,
            **{f.name: to_wire(getattr(value, f.name)) for f in fields(value)},
        }
    if isinstance(value, dict):
        return {k: to_wire(v) for k, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [to_wire(v) for v in value]
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("Nonfinite numbers must use the explicit -inf volume sentinel")
    return value


def from_wire(value):
    if isinstance(value, list):
        return [from_wire(v) for v in value]
    if isinstance(value, dict):
        data = {k: from_wire(v) for k, v in value.items() if k != "_type"}
        if "_type" in value:
            cls = _TYPES.get(value["_type"])
            if cls is None or set(data) - {f.name for f in fields(cls)}:
                raise ValueError("Unknown contract type or fields")
            return cls(**data)
        return data
    return value
