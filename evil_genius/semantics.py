"""Authoritative action definitions and pure, fresh-state mutation preflight.

This module is shared with the Live script. It intentionally imports no Live API
or model client. Native unit mappings and observability are adapter capabilities,
not assumptions made by these rules.
"""

import math
from uuid import UUID

from .contracts import (
    NEG_INF,
    SUPPORTED_LIVE,
    Command,
    ControlState,
    LiveSnapshot,
    MutationPlan,
    PlannedWrite,
    TargetRef,
    UndoRecord,
    UndoValue,
)

# Fixed, user-visible configuration. The interpreter chooses a category, never
# estimates an increment. Configure these before creating commands in a session.
PRESETS = {
    "volume": {"slight": 1.0, "default": 3.0, "large": 6.0},
    "tempo": {"slight": 5.0, "default": 10.0, "large": 20.0},
    "pan": {"slight": 10.0, "default": 25.0, "large": 50.0},
}


def _action(
    meaning,
    intents,
    arguments,
    targets,
    units,
    defaults,
    preconditions,
    controls,
    postconditions,
    undo_eligible,
):
    return {
        "meaning": meaning,
        "intents": intents,
        "arguments": arguments,
        "targets": targets,
        "units": units,
        "defaults": defaults,
        "preconditions": preconditions,
        "controls": controls,
        "postconditions": postconditions,
        "undo_eligible": undo_eligible,
    }


_MIXER_GUARDS = (
    "Fresh supported audio/MIDI identity; enabled and observable affected control",
    "No active recording; affected native automation neither playing nor overridden",
    "All affected targets pass preflight before the first write",
)
_NUMERIC_ARGS = {
    "mode": ("absolute", "relative", "qualitative"),
    "amount": "Finite number; relative amounts positive; absolute volume also '-inf'",
    "direction": ("increase", "decrease"),
    "magnitude": ("slight", "default", "large"),
}
ACTION_REGISTRY = {
    "volume": _action(
        "Set or adjust a track fader in dB; qualitative muted increases only unmute",
        ("turn up/down", "raise/lower volume", "set level"),
        dict(_NUMERIC_ARGS),
        ("audio", "midi"),
        ("dB",),
        {"magnitude": "default", "unmuted_infinite_increase_dB": -24.0},
        _MIXER_GUARDS + ("Validated dB mapping and bounds for fader changes",),
        ("volume", "mute"),
        (
            "Exact bounded dB result, no clamping",
            "Explicit numeric edits preserve mute",
            "Qualitative muted increase preserves fader; muted decrease is already muted",
            "Explicit relative increase from -inf requires an absolute target",
        ),
        True,
    ),
    "pan": _action(
        "Set ordinary stereo pan on the -50 left to +50 right scale",
        ("pan left/right", "center", "hard left/right"),
        dict(_NUMERIC_ARGS),
        ("audio", "midi"),
        ("pan_points",),
        {"magnitude": "default"},
        _MIXER_GUARDS + ("Validated ordinary stereo mode; split stereo is rejected",),
        ("pan",),
        ("Exact bounded pan result; preserve mode and split positions",),
        True,
    ),
    "tempo": _action(
        "Set or adjust song tempo in BPM",
        ("set tempo", "speed up", "slow down"),
        dict(_NUMERIC_ARGS),
        ("song",),
        ("BPM",),
        {"magnitude": "default"},
        _MIXER_GUARDS[1:] + ("Tempo not externally governed",),
        ("tempo",),
        ("Exact bounded BPM result; do not alter sync settings",),
        True,
    ),
    "mute": _action(
        "Set the target's own mute flag, not a group or routing state",
        ("mute", "unmute"),
        {"enabled": "bool"},
        ("audio", "midi"),
        (),
        {},
        _MIXER_GUARDS,
        ("mute",),
        ("Requested own mute state; preserve fader",),
        True,
    ),
    "solo": _action(
        "Additive or supported-scope exclusive solo; targeted unsolo",
        ("solo additively", "solo exclusively", "unsolo"),
        {"enabled": "bool", "mode": ("additive", "exclusive")},
        ("audio", "midi"),
        (),
        {"mode": "Required for enabled solo; absent for unsolo"},
        _MIXER_GUARDS,
        ("solo",),
        (
            "Exclusive clears only supported audio/MIDI solos",
            "Preserve excluded solos and report them; no audibility guarantee",
        ),
        True,
    ),
    "play": _action(
        "Resume playback at the current song position",
        ("play", "resume"),
        {},
        ("song",),
        (),
        {},
        ("Verified resume capability; no external transport governance",),
        ("playing",),
        ("Playing; no seeking or Session clip restart",),
        False,
    ),
    "stop": _action(
        "Stop playback without rewinding or stopping all clips",
        ("stop",),
        {},
        ("song",),
        (),
        {},
        ("Verified stop capability; no external transport governance",),
        ("playing",),
        ("Stopped; no rewind or separate stop-all-clips",),
        False,
    ),
    "restart": _action(
        "Start playback from song beginning, not the start marker or loop start",
        ("restart", "play from beginning"),
        {},
        ("song",),
        (),
        {},
        ("Verified restart capability; no external transport governance", "Not recording"),
        ("song_time", "playing"),
        ("Playing from song beginning; no Session clip restart",),
        False,
    ),
    "undo": _action(
        "Restore raw prior values of the last actual engine mixer/tempo edit",
        ("undo",),
        {},
        ("recorded identities",),
        (),
        {},
        _MIXER_GUARDS
        + (
            "Same session; every recorded identity still valid",
            "Tempo restoration also checks external tempo governance",
        ),
        ("volume", "pan", "mute", "solo", "tempo"),
        (
            "Overwrite intervening manual edits with recorded raw before-values",
            "Consume slot only after verified restoration; never use Live global undo",
        ),
        False,
    ),
}
for _operation, _definition in ACTION_REGISTRY.items():
    _definition["operation"] = _operation


class _Refusal(Exception):
    def __init__(self, reason, needs_absolute=False):
        super().__init__(reason)
        self.needs_absolute = needs_absolute


def _require(condition, reason):
    if not condition:
        raise _Refusal(reason)


def _number(value):
    if type(value) not in (int, float):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _identity(ref):
    return (
        type(ref) is TargetRef
        and type(ref.session_id) is str
        and bool(ref.session_id)
        and type(ref.track_id) is str
        and bool(ref.track_id)
    )


def _validate(command):
    _require(type(command) is Command, "Expected a typed Command")
    _require(type(command.request_id) is str, "Request identity must be a UUID string")
    try:
        UUID(command.request_id)
    except (ValueError, AttributeError):
        raise _Refusal("Request identity must be a UUID string")
    _require(
        type(command.session_id) is str and bool(command.session_id), "Session identity is required"
    )
    _require(
        type(command.operation) is str and command.operation in ACTION_REGISTRY,
        "Unsupported operation",
    )
    op = command.operation
    if op in ("volume", "pan", "mute", "solo"):
        _require(_identity(command.target), "A grounded track identity is required")
        _require(command.target.session_id == command.session_id, "Stale target session")
    else:
        _require(command.target is None, "This operation does not take a track target")
    allowed = set()
    if op in ("volume", "pan", "tempo"):
        allowed = {"mode", "amount", "unit", "direction", "magnitude"}
        _require(
            command.mode in ("absolute", "relative", "qualitative"),
            "Numeric operation requires absolute, relative, or qualitative mode",
        )
        _require(
            command.unit == {"volume": "dB", "pan": "pan_points", "tempo": "BPM"}[op],
            "Missing or incorrect units",
        )
        if command.mode == "absolute":
            _require(
                _number(command.amount) or (op == "volume" and command.amount == NEG_INF),
                "Absolute amount must be finite (or -inf for volume)",
            )
            _require(
                command.direction is None and command.magnitude is None,
                "Absolute requests cannot include relative direction or magnitude",
            )
        else:
            _require(command.direction in ("increase", "decrease"), "A direction is required")
            if command.mode == "relative":
                _require(
                    _number(command.amount) and command.amount > 0,
                    "Relative amount must be a positive finite number",
                )
                _require(
                    command.magnitude is None, "Numeric relative requests cannot include magnitude"
                )
            else:
                _require(
                    command.amount is None, "Qualitative requests cannot invent a numeric amount"
                )
                _require(
                    command.magnitude is None
                    or command.magnitude in ("slight", "default", "large"),
                    "Unknown qualitative magnitude",
                )
    elif op == "mute":
        allowed = {"enabled"}
        _require(type(command.enabled) is bool, "Mute requires an explicit boolean state")
    elif op == "solo":
        allowed = {"enabled", "mode"}
        _require(type(command.enabled) is bool, "Solo requires an explicit boolean state")
        _require(
            command.mode in ("additive", "exclusive") if command.enabled else command.mode is None,
            "Choose additive or exclusive solo; targeted unsolo takes no mode",
        )
    for field in ("mode", "amount", "unit", "direction", "magnitude", "enabled"):
        _require(
            field in allowed or getattr(command, field) is None,
            "Unexpected argument for " + op + ": " + field,
        )


def _track(snapshot, ref):
    _require(_identity(ref) and ref.session_id == snapshot.session_id, "Stale track identity")
    matches = [track for track in snapshot.tracks if track.ref == ref]
    _require(len(matches) == 1, "Track was deleted, replaced, or its identity is ambiguous")
    track = matches[0]
    _require(
        track.eligible is True and track.kind in ("audio", "midi"),
        "Only supported audio/MIDI tracks may be changed; groups, returns and master are excluded",
    )
    return track


def _control(snapshot, target, name):
    if target is None:
        _require(name == "tempo", "Invalid song control")
        control = snapshot.tempo
    else:
        control = _track(snapshot, target).controls.get(name)
    _require(type(control) is ControlState, "Required control is unavailable: " + name)
    _require(
        control.available is True and control.enabled is True,
        control.reason or "Required control is unavailable or disabled: " + name,
    )
    _require(
        control.raw is not None and control.value is not None,
        "Required control readback is unavailable: " + name,
    )
    if name in ("mute", "solo"):
        _require(
            type(control.value) is bool and type(control.raw) is bool,
            "Boolean control readback is unknown: " + name,
        )
    else:
        _require(_number(control.raw), "Native numeric readback is unavailable: " + name)
    return control


def _guard(snapshot, control, name):
    _require(
        snapshot.recording is False,
        "Can't modify mixer or tempo while recording is active or unknown",
    )
    if name == "tempo":
        _require(
            snapshot.tempo_governed is False,
            "Tempo is externally governed or synchronization state is unknown",
        )
    if control.automation in ("playing", "overridden"):
        raise _Refusal("Can't modify that, it's automated.")
    _require(
        control.automation == "none" or (name == "solo" and control.automation == "nonautomatable"),
        "Required native automation observability is unavailable: " + name,
    )


def _preserve(plan, target, control, raw):
    _require(raw is not None, "Required preservation readback is unavailable: " + control)
    if not any(item.target == target and item.control == control for item in plan.preserve):
        plan.preserve.append(UndoValue(target, control, raw))


def _preserve_related(plan, snapshot, target, name):
    if target is None:
        return
    track = _track(snapshot, target)
    related = {"volume": ("mute",), "mute": ("volume",), "pan": ()}.get(name, ())
    for key in related:
        state = track.controls.get(key)
        # Unit conversion can be unavailable while raw fader preservation is
        # still observable. Only a genuinely absent fader can be skipped.
        if key == "volume" and (state is None or (state.available is False and state.raw is None)):
            continue
        _require(
            type(state) is ControlState, "Required preservation readback is unavailable: " + key
        )
        _preserve(plan, target, key, state.raw)
    if name == "pan":
        _require(track.pan_mode == "stereo", "Split-stereo or unknown pan mode cannot be edited")
        _preserve(plan, target, "pan_mode", track.pan_mode)
        for key in ("pan_left", "pan_right"):
            if key in track.controls:
                _preserve(plan, target, key, track.controls[key].raw)


def _preserve_other_solos(plan, snapshot):
    changed = {(write.target, write.control) for write in plan.writes}
    for track in snapshot.tracks:
        if "solo" in track.controls and (track.ref, "solo") not in changed:
            state = track.controls["solo"]
            if state.available is False and state.raw is None:
                continue  # An absent control (e.g. master solo), not an unknown existing flag.
            raw = track.controls["solo"].raw
            _require(type(raw) is bool, "Remaining solo state is unknown")
            _preserve(plan, track.ref, "solo", raw)


def _append(plan, snapshot, target, name, value, unit, raw=False):
    control = _control(snapshot, target, name)
    current = control.raw if raw else control.value
    if current == value:
        return
    _guard(snapshot, control, name)
    _preserve_related(plan, snapshot, target, name)
    plan.writes.append(PlannedWrite(target, name, value, unit, raw))


def _numeric_result(command, state):
    op = command.operation
    _require(state.unit == command.unit, "Validated unit mapping is unavailable: " + op)
    _require(
        _number(state.value) or (op == "volume" and state.value == NEG_INF),
        "Current value is unavailable or invalid: " + op,
    )
    if command.mode == "absolute":
        result = command.amount
    else:
        if state.value == NEG_INF:
            if command.direction == "decrease":
                return NEG_INF
            if command.mode == "relative":
                raise _Refusal("A relative increase from -inf requires an absolute dB target", True)
            result = -24.0
        else:
            amount = command.amount
            if command.mode == "qualitative":
                amount = PRESETS[op].get(command.magnitude or "default")
                _require(
                    _number(amount) and amount > 0, "Configured qualitative increment is invalid"
                )
            result = state.value + (amount if command.direction == "increase" else -amount)
    _require(_number(state.maximum), "Validated upper bound is unavailable: " + op)
    _require(
        _number(state.minimum) or (op == "volume" and state.minimum == NEG_INF),
        "Validated lower bound is unavailable: " + op,
    )
    _require(
        state.minimum == NEG_INF or state.minimum <= state.maximum,
        "Validated parameter bounds are inconsistent: " + op,
    )
    if op == "pan":
        _require(
            state.minimum >= -50 and state.maximum <= 50,
            "Validated ordinary-pan range is inconsistent",
        )
    if op == "volume" and state.minimum == NEG_INF and result != NEG_INF:
        _require(_number(state.finite_floor), "Validated finite volume floor is unavailable")
        _require(
            result > state.finite_floor,
            f"Requested result {result} dB is outside finite range greater than {state.finite_floor} to {state.maximum}; use -inf for silence",
        )
    valid = (
        state.minimum == NEG_INF
        if result == NEG_INF
        else _number(result)
        and result <= state.maximum
        and (state.minimum == NEG_INF or result >= state.minimum)
    )
    _require(
        valid,
        f"Requested result {result} {command.unit} is outside usable range {state.minimum} to {state.maximum}",
    )
    return result


def _plan_undo(plan, snapshot, record):
    _require(
        type(record) is UndoRecord and type(record.values) is list and bool(record.values),
        "There is no engine mutation to undo",
    )
    _require(
        len(record.values) == 1
        or all(type(saved) is UndoValue and saved.control == "solo" for saved in record.values),
        "An undo record must represent one supported semantic action",
    )
    _require(record.session_id == snapshot.session_id, "Undo belongs to a stale session")
    seen = set()
    for saved in record.values:
        _require(
            type(saved) is UndoValue
            and saved.control in ("volume", "pan", "mute", "solo", "tempo"),
            "Invalid undo control",
        )
        _require((saved.target is None) == (saved.control == "tempo"), "Invalid undo target")
        if saved.target is not None:
            _require(_identity(saved.target), "Invalid undo identity")
        key = (saved.target, saved.control)
        _require(key not in seen, "Duplicate undo control")
        seen.add(key)
        _require(
            type(saved.raw) is bool if saved.control in ("mute", "solo") else _number(saved.raw),
            "Invalid saved raw undo value",
        )
        control = _control(snapshot, saved.target, saved.control)
        # Undo guards apply even when a manual edit already restored a value:
        # consuming the slot must not bypass freshness or active recording.
        _guard(snapshot, control, saved.control)
        if saved.control in ("volume", "pan", "tempo"):
            _require(
                control.unit
                == {"volume": "dB", "pan": "pan_points", "tempo": "BPM"}[saved.control],
                "Validated unit mapping is unavailable for undo",
            )
        if saved.control == "pan":
            _require(
                _track(snapshot, saved.target).pan_mode == "stereo",
                "Cannot restore ordinary pan in split-stereo or unknown mode",
            )
        _append(plan, snapshot, saved.target, saved.control, saved.raw, control.unit, raw=True)
    if any(saved.control == "solo" for saved in record.values):
        _preserve_other_solos(plan, snapshot)
    plan.reason = "Restore recorded raw values, overwriting any intervening manual edits"


def plan_command(command, snapshot, undo_record=None):
    """Return a fully preflighted plan or a refusal with *no* executable writes.

    Call in Live's serialized execution context against a fresh snapshot. This
    never computes a relative adjustment from the interpreter's earlier state.
    """
    plan = MutationPlan(command)
    try:
        _validate(command)
        _require(type(snapshot) is LiveSnapshot, "A typed Live snapshot is required")
        _require(
            command.session_id == snapshot.session_id,
            "Stale session; reconnect invalidated this command",
        )
        _require(
            snapshot.ready is True and snapshot.live_version == SUPPORTED_LIVE,
            "Live is not ready for verified mutations: " + "; ".join(snapshot.reasons),
        )
        op = command.operation
        if op in ("play", "stop", "restart"):
            _require(type(snapshot.playing) is bool, "Playback state is unknown")
            if op != "restart" and snapshot.playing == (op == "play"):
                plan.reason = "Already playing" if snapshot.playing else "Already stopped"
                return plan
            _require(
                snapshot.transport_governed is False,
                "Transport is externally governed or synchronization state is unknown",
            )
            _require(
                snapshot.capabilities.get(op) is True,
                "Verified transport capability is unavailable: " + op,
            )
            if op == "restart":
                _require(
                    snapshot.recording is False,
                    "Restart is blocked while recording is active or unknown",
                )
                _require(_number(snapshot.song_time), "Song position readback is unavailable")
            if op != "restart" or not snapshot.playing:
                plan.writes.append(PlannedWrite(None, "playing", op != "stop", "bool"))
            else:
                _preserve(plan, None, "playing", True)
            if op == "restart":
                # Seek last: continuation can restore the previous stopped
                # position over an earlier seek. Already-playing restart only seeks.
                plan.writes.append(PlannedWrite(None, "song_time", 0.0, "beats"))
            plan.reason = ACTION_REGISTRY[op]["meaning"]
            return plan
        if op == "undo":
            _plan_undo(plan, snapshot, undo_record)
            return plan
        plan.undo_eligible = True
        if op in ("volume", "pan", "tempo"):
            if op == "volume":
                mute = _control(snapshot, command.target, "mute")
                if command.mode == "qualitative" and mute.value:
                    if command.direction == "decrease":
                        plan.reason = "That is already muted"
                        return plan
                    _append(plan, snapshot, command.target, "mute", False, "bool")
                    plan.reason = "Unmute only; preserve the fader (no audibility guarantee)"
                    return plan
            if op == "pan":
                _require(
                    _track(snapshot, command.target).pan_mode == "stereo",
                    "Split-stereo or unknown pan mode cannot be edited; mode and channel positions preserved",
                )
            state = _control(snapshot, command.target, op)
            value = _numeric_result(command, state)
            _append(plan, snapshot, command.target, op, value, command.unit)
            plan.reason = (
                "Already at minimum"
                if value == NEG_INF and not plan.writes
                else "Already satisfied"
            )
            if plan.writes:
                plan.reason = f"Set {op} to {value} {command.unit}"
            if op == "volume" and mute.value:
                plan.reason += "; track remains muted"
        elif op == "mute":
            _append(plan, snapshot, command.target, "mute", command.enabled, "bool")
            plan.reason = "Set own mute state" if plan.writes else "Already satisfied"
        elif op == "solo":
            _track(snapshot, command.target)
            if command.enabled and command.mode == "exclusive":
                for track in snapshot.tracks:
                    if track.eligible is True and track.kind in ("audio", "midi"):
                        state = _control(snapshot, track.ref, "solo")
                        desired = track.ref == command.target
                        _append(plan, snapshot, track.ref, "solo", desired, "bool")
                        if state.value == desired:
                            _preserve(plan, track.ref, "solo", state.raw)
                    elif "solo" in track.controls:
                        state = track.controls["solo"]
                        if state.available is not False or state.raw is not None:
                            _preserve(plan, track.ref, "solo", state.raw)
                plan.reason = (
                    "Exclusive solo within supported tracks only; excluded solos are unchanged"
                )
            else:
                _append(plan, snapshot, command.target, "solo", command.enabled, "bool")
                plan.reason = "Set target solo only" if plan.writes else "Already satisfied"
            if plan.writes:
                _preserve_other_solos(plan, snapshot)
        return plan
    except _Refusal as error:
        return MutationPlan(
            command, reason=str(error), rejected=True, needs_absolute=error.needs_absolute
        )


def _observed(snapshot, target, name):
    if name == "tempo" and target is None:
        return snapshot.tempo
    matches = [track for track in snapshot.tracks if track.ref == target]
    if len(matches) != 1:
        return None
    track = matches[0]
    if name == "pan_mode":
        return ControlState(raw=track.pan_mode, value=track.pan_mode)
    return track.controls.get(name)


def _matches(actual, expected, tolerance=0.0):
    if type(actual) is bool or type(expected) is bool:
        return type(actual) is type(expected) and actual == expected
    if _number(actual) and _number(expected):
        return _number(tolerance) and tolerance >= 0 and abs(actual - expected) <= tolerance
    return actual == expected


def make_undo_record(command, before, after, plan):
    """Save exact raw before-values only for a verified actual eligible change.

    The adapter must additionally verify its complete readback/transition result.
    A partial action or failed preservation cannot create a successful undo slot.
    """
    if (
        type(command) is not Command
        or type(plan) is not MutationPlan
        or type(before) is not LiveSnapshot
        or type(after) is not LiveSnapshot
        or plan.command != command
        or plan.rejected
        or not plan.undo_eligible
        or command.operation not in ("volume", "pan", "tempo", "mute", "solo")
        or not plan.writes
        or before.session_id != after.session_id
        or command.session_id != before.session_id
        or before.instance_id != after.instance_id
    ):
        return None
    values = []
    seen = set()
    for write in plan.writes:
        if write.control not in ("volume", "pan", "tempo", "mute", "solo") or write.raw:
            return None
        old = _observed(before, write.target, write.control)
        new = _observed(after, write.target, write.control)
        key = (write.target, write.control)
        if old is None or new is None or old.raw is None or new.raw is None or key in seen:
            return None
        seen.add(key)
        if not _matches(new.value, write.value, new.tolerance):
            return None
        if old.raw != new.raw:
            values.append(UndoValue(write.target, write.control, old.raw))
    for preserved in plan.preserve:
        observed = _observed(after, preserved.target, preserved.control)
        if observed is None or not _matches(observed.raw, preserved.raw):
            return None
    if not values:
        return None
    return UndoRecord(before.session_id, command.request_id, values)
