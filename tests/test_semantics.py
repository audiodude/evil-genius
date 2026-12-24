"""Behavioral rules independent of transport and native unit conversion."""

from copy import deepcopy
from dataclasses import replace
from uuid import uuid4

import pytest

from evil_genius.contracts import (
    NEG_INF,
    Command,
    ControlState,
    LiveSnapshot,
    TargetRef,
    TrackState,
    UndoRecord,
    UndoValue,
)
from evil_genius.semantics import PRESETS, make_undo_record, plan_command

REF = TargetRef("session", "bass")
OTHER = TargetRef("session", "drums")


def control(raw, value=None, unit="bool", minimum=None, maximum=None, automation="none"):
    return ControlState(
        raw=raw,
        value=raw if value is None else value,
        unit=unit,
        minimum=minimum,
        maximum=maximum,
        available=True,
        enabled=True,
        automation=automation,
        finite_floor=-70.0 if unit == "dB" and minimum == NEG_INF else None,
    )


def track(ref=REF, kind="audio", mute=False, solo=False):
    return TrackState(
        ref,
        "Bass",
        kind,
        hierarchy=["Folded group"],
        eligible=kind in ("audio", "midi"),
        pan_mode="stereo",
        controls={
            "volume": control(0.63, -12.0, "dB", NEG_INF, 6.0),
            "pan": control(-0.6, -30.0, "pan_points", -50.0, 50.0),
            "mute": control(mute),
            "solo": control(solo, automation="nonautomatable"),
        },
    )


def state():
    return LiveSnapshot(
        "instance",
        "session",
        "12.4.17",
        ready=True,
        tracks=[track()],
        tempo=control(120.0, unit="BPM", minimum=20.0, maximum=999.0),
        playing=False,
        song_time=32.0,
        recording=False,
        tempo_governed=False,
        transport_governed=False,
        capabilities={"play": True, "stop": True, "restart": True},
    )


def command(operation="volume", **kwargs):
    fields = {"request_id": str(uuid4()), "session_id": "session", "operation": operation}
    if operation in ("volume", "pan", "mute", "solo"):
        fields["target"] = REF
    if operation in ("volume", "pan", "tempo"):
        fields.update(
            mode="qualitative",
            direction="increase",
            unit={"volume": "dB", "pan": "pan_points", "tempo": "BPM"}[operation],
        )
    fields.update(kwargs)
    return Command(**fields)


def planned_values(plan):
    assert not plan.rejected, plan.reason
    return {(write.target, write.control): write.value for write in plan.writes}


def preserved_values(plan):
    return {(saved.target, saved.control): saved.raw for saved in plan.preserve}


@pytest.mark.parametrize("magnitude,expected", [("slight", -11.0), (None, -9.0), ("large", -6.0)])
def test_volume_qualitative_increments(magnitude, expected):
    snapshot = state()
    plan = plan_command(command(magnitude=magnitude), snapshot)
    assert planned_values(plan) == {(REF, "volume"): expected}
    assert preserved_values(plan)[REF, "mute"] is False
    assert snapshot.tracks[0].controls["volume"].value == -12.0


def test_fixed_configured_preset_changes_actual_result(monkeypatch):
    monkeypatch.setitem(PRESETS["volume"], "default", 2.0)
    assert planned_values(plan_command(command(), state())) == {(REF, "volume"): -10.0}


@pytest.mark.parametrize("automation", ["playing", "overridden", "unknown"])
def test_muted_qualitative_increase_checks_activator_not_fader(automation):
    snapshot = state()
    snapshot.tracks[0].controls["mute"].raw = True
    snapshot.tracks[0].controls["mute"].value = True
    snapshot.tracks[0].controls["volume"].automation = automation
    plan = plan_command(command(), snapshot)
    assert planned_values(plan) == {(REF, "mute"): False}
    assert preserved_values(plan)[REF, "volume"] == 0.63
    snapshot.tracks[0].controls["mute"].automation = automation
    refused = plan_command(command(), snapshot)
    assert refused.rejected and not refused.writes


def test_qualitative_muted_decrease_is_noop_even_when_fader_automated():
    snapshot = state()
    snapshot.tracks[0].controls["mute"] = control(True)
    snapshot.tracks[0].controls["volume"].automation = "playing"
    plan = plan_command(command(direction="decrease"), snapshot)
    assert planned_values(plan) == {}
    assert "already muted" in plan.reason.lower()


@pytest.mark.parametrize(
    "mode,amount,direction,expected",
    [
        ("relative", 6.0, "increase", -6.0),
        ("absolute", -18.0, None, -18.0),
        ("absolute", NEG_INF, None, NEG_INF),
    ],
)
def test_explicit_volume_preserves_muted_state(mode, amount, direction, expected):
    snapshot = state()
    snapshot.tracks[0].controls["mute"] = control(True, automation="playing")
    plan = plan_command(command(mode=mode, amount=amount, direction=direction), snapshot)
    assert planned_values(plan) == {(REF, "volume"): expected}
    assert preserved_values(plan)[REF, "mute"] is True
    assert "muted" in plan.reason


@pytest.mark.parametrize(
    "mode,direction,expected,clarify",
    [
        ("qualitative", "increase", -24.0, False),
        ("relative", "increase", None, True),
        ("qualitative", "decrease", None, False),
        ("relative", "decrease", None, False),
    ],
)
def test_infinite_fader_policy(mode, direction, expected, clarify):
    snapshot = state()
    snapshot.tracks[0].controls["volume"] = control(0.0, NEG_INF, "dB", NEG_INF, 6.0)
    plan = plan_command(
        command(mode=mode, direction=direction, amount=6.0 if mode == "relative" else None),
        snapshot,
    )
    assert plan.needs_absolute is clarify
    assert plan.rejected is clarify
    if expected is None:
        assert not plan.writes
    else:
        assert planned_values(plan) == {(REF, "volume"): expected}


def test_muted_infinite_fader_unmutes_without_fallback():
    snapshot = state()
    snapshot.tracks[0].controls["mute"] = control(True)
    snapshot.tracks[0].controls["volume"] = control(0.0, NEG_INF, "dB", NEG_INF, 6.0)
    plan = plan_command(command(), snapshot)
    assert planned_values(plan) == {(REF, "mute"): False}
    assert preserved_values(plan)[REF, "volume"] == 0.0


@pytest.mark.parametrize("operation,amount", [("volume", 7.0), ("pan", 51.0), ("tempo", 1000.0)])
def test_out_of_bounds_rejected_not_clamped(operation, amount):
    plan = plan_command(command(operation, mode="absolute", amount=amount, direction=None), state())
    assert plan.rejected and not plan.writes
    assert str(amount) in plan.reason


def test_finite_lower_bound_is_not_treated_as_infinite():
    snapshot = state()
    snapshot.tracks[0].controls["volume"].minimum = -60.0
    for amount in (-61.0, NEG_INF):
        plan = plan_command(command(mode="absolute", amount=amount, direction=None), snapshot)
        assert plan.rejected and not plan.writes


@pytest.mark.parametrize(
    "mode,amount,magnitude,expected",
    [
        ("qualitative", None, "large", 20.0),
        ("absolute", 50.0, None, 50.0),
        ("absolute", -50.0, None, -50.0),
        ("absolute", 0.0, None, 0.0),
    ],
)
def test_ordinary_pan_arithmetic_and_endpoints(mode, amount, magnitude, expected):
    plan = plan_command(
        command(
            "pan",
            mode=mode,
            amount=amount,
            magnitude=magnitude,
            direction="increase" if mode == "qualitative" else None,
        ),
        state(),
    )
    assert planned_values(plan) == {(REF, "pan"): expected}
    assert preserved_values(plan)[REF, "pan_mode"] == "stereo"


def test_relative_pan_overflow_is_rejected():
    snapshot = state()
    snapshot.tracks[0].controls["pan"].value = 30.0
    plan = plan_command(command("pan"), snapshot)
    assert plan.rejected and not plan.writes
    assert "55.0" in plan.reason


@pytest.mark.parametrize("mode", ["split", None, "unknown"])
def test_nonordinary_pan_rejected_without_changing_channel_positions(mode):
    snapshot = state()
    snapshot.tracks[0].pan_mode = mode
    snapshot.tracks[0].controls["pan_left"] = control(-0.4)
    snapshot.tracks[0].controls["pan_right"] = control(0.8)
    before = deepcopy(snapshot)
    plan = plan_command(command("pan"), snapshot)
    assert plan.rejected and not plan.writes
    assert snapshot == before


@pytest.mark.parametrize("automation", ["playing", "overridden", "unknown", "nonautomatable"])
def test_numeric_automation_fails_closed(automation):
    snapshot = state()
    snapshot.tracks[0].controls["volume"].automation = automation
    plan = plan_command(command(), snapshot)
    assert plan.rejected and not plan.writes


@pytest.mark.parametrize(
    "field,value",
    [
        ("available", None),
        ("available", False),
        ("enabled", None),
        ("enabled", False),
        ("raw", None),
        ("value", None),
        ("minimum", None),
        ("maximum", None),
        ("unit", "normalized"),
    ],
)
def test_unknown_or_unavailable_volume_rejected(field, value):
    snapshot = state()
    setattr(snapshot.tracks[0].controls["volume"], field, value)
    plan = plan_command(command(), snapshot)
    assert plan.rejected and not plan.writes


@pytest.mark.parametrize("kind", ["group", "return", "master"])
def test_excluded_kind_cannot_be_mutated_even_if_eligible_bit_wrong(kind):
    snapshot = state()
    snapshot.tracks[0].kind = kind
    snapshot.tracks[0].eligible = True
    plan = plan_command(command("mute", enabled=True), snapshot)
    assert plan.rejected and not plan.writes


def test_grouped_midi_child_is_supported_but_missing_fader_is_not():
    snapshot = state()
    snapshot.tracks[0].kind = "midi"
    assert planned_values(plan_command(command(), snapshot)) == {(REF, "volume"): -9.0}
    snapshot.tracks[0].controls["volume"].available = False
    assert plan_command(command(), snapshot).rejected


@pytest.mark.parametrize("recording", [True, None])
@pytest.mark.parametrize("operation", ["volume", "pan", "tempo", "mute", "solo", "restart"])
def test_recording_and_unknown_recording_block_mutations(operation, recording):
    snapshot = state()
    snapshot.recording = recording
    extras = {"enabled": True} if operation in ("mute", "solo") else {}
    if operation == "solo":
        extras["mode"] = "additive"
    plan = plan_command(command(operation, **extras), snapshot)
    assert plan.rejected and not plan.writes


def test_stop_remains_available_during_recording_without_seek():
    snapshot = state()
    snapshot.recording = True
    snapshot.playing = True
    plan = plan_command(command("stop"), snapshot)
    assert planned_values(plan) == {(None, "playing"): False}
    assert not plan.undo_eligible


@pytest.mark.parametrize("governed", [True, None])
def test_corresponding_external_governance_blocks_tempo_and_transport(governed):
    snapshot = state()
    snapshot.tempo_governed = governed
    snapshot.transport_governed = governed
    for operation in ("tempo", "play", "restart"):
        plan = plan_command(command(operation), snapshot)
        assert plan.rejected and not plan.writes
    assert planned_values(plan_command(command(), snapshot)) == {(REF, "volume"): -9.0}


def test_transport_transitions_and_noops():
    snapshot = state()
    assert planned_values(plan_command(command("stop"), snapshot)) == {}
    assert planned_values(plan_command(command("play"), snapshot)) == {(None, "playing"): True}
    snapshot.playing = True
    assert planned_values(plan_command(command("play"), snapshot)) == {}


@pytest.mark.parametrize("operation", ["play", "stop", "restart"])
def test_unknown_transport_capability_is_not_safe(operation):
    snapshot = state()
    snapshot.playing = operation == "stop"
    snapshot.capabilities.pop(operation)
    assert plan_command(command(operation), snapshot).rejected


@pytest.mark.parametrize("enabled,mode", [(True, "additive"), (False, None)])
def test_targeted_solo_changes_only_target(enabled, mode):
    snapshot = state()
    snapshot.tracks[0].controls["solo"] = control(not enabled, automation="nonautomatable")
    snapshot.tracks.append(track(OTHER, solo=True))
    plan = plan_command(command("solo", enabled=enabled, mode=mode), snapshot)
    assert planned_values(plan) == {(REF, "solo"): enabled}


def exclusive_snapshot():
    snapshot = state()
    snapshot.tracks.extend(
        [
            track(OTHER, solo=True),
            track(TargetRef("session", "group"), "group", solo=True),
            track(TargetRef("session", "return"), "return", solo=True),
        ]
    )
    return snapshot


def test_exclusive_scope_preserves_excluded_solos():
    snapshot = exclusive_snapshot()
    plan = plan_command(command("solo", enabled=True, mode="exclusive"), snapshot)
    assert planned_values(plan) == {(REF, "solo"): True, (OTHER, "solo"): False}
    assert preserved_values(plan)[TargetRef("session", "group"), "solo"] is True
    assert preserved_values(plan)[TargetRef("session", "return"), "solo"] is True


def test_exclusive_preflights_later_control_before_any_write():
    snapshot = exclusive_snapshot()
    snapshot.tracks[1].controls["solo"].enabled = False
    plan = plan_command(command("solo", enabled=True, mode="exclusive"), snapshot)
    assert plan.rejected and plan.writes == []


def test_track_identity_survives_reorder_but_never_substitutes_a_name():
    snapshot = state()
    snapshot.tracks.append(track(OTHER))
    snapshot.tracks.reverse()
    assert planned_values(plan_command(command(), snapshot)) == {(REF, "volume"): -9.0}
    snapshot.tracks[1].ref = TargetRef("session", "replacement")
    assert plan_command(command(), snapshot).rejected
    snapshot.session_id = "new-session"
    assert plan_command(command(), snapshot).rejected


@pytest.mark.parametrize(
    "changes",
    [
        {"operation": "set_property"},
        {"operation": "track.volume"},
        {"request_id": "not-a-uuid"},
        {"amount": 3.0},
        {"direction": "right"},
        {"magnitude": "huge"},
        {"unit": "percent"},
        {"enabled": True},
        {"mode": "absolute", "amount": -12.0},
        {"mode": "relative", "amount": True},
        {"mode": "relative", "amount": -3.0},
        {"mode": "relative", "amount": 0.0},
        {"mode": "relative", "amount": float("nan")},
        {"mode": "relative", "amount": float("inf")},
        {"mode": "relative", "amount": NEG_INF},
        {"mode": "relative", "amount": 3.0, "magnitude": "large"},
        {"target": None},
        {"target": TargetRef("other-session", "bass")},
    ],
)
def test_typed_boundary_rejects_invalid_argument_combinations(changes):
    plan = plan_command(replace(command(), **changes), state())
    assert plan.rejected and not plan.writes


@pytest.mark.parametrize(
    "cmd",
    [
        command("solo", enabled=True),
        command("solo", enabled=False, mode="exclusive"),
        command("mute", enabled=1),
        command("play", target=REF),
        command("pan", mode="absolute", direction=None, amount=NEG_INF),
        command("tempo", mode="absolute", direction=None, amount=NEG_INF),
    ],
)
def test_required_solo_mode_boolean_and_target_contracts(cmd):
    plan = plan_command(cmd, state())
    assert plan.rejected and not plan.writes


def volume_record():
    before = state()
    cmd = command()
    plan = plan_command(cmd, before)
    after = deepcopy(before)
    after.tracks[0].controls["volume"].value = -9.0
    after.tracks[0].controls["volume"].raw = 0.70123456789
    record = make_undo_record(cmd, before, after, plan)
    assert record is not None
    return before, after, record


def test_undo_restores_exact_raw_before_after_intervening_manual_edit():
    before, current, record = volume_record()
    current.tracks[0].controls["volume"].raw = 0.91
    current.tracks[0].controls["volume"].value = 2.0
    plan = plan_command(command("undo"), current, record)
    assert planned_values(plan) == {(REF, "volume"): before.tracks[0].controls["volume"].raw}
    assert plan.writes[0].raw is True
    assert not plan.undo_eligible
    assert preserved_values(plan)[REF, "mute"] is False


def test_qualitative_unmute_undo_restores_mute_not_fader():
    before = state()
    before.tracks[0].controls["mute"] = control(True)
    cmd = command()
    plan = plan_command(cmd, before)
    after = deepcopy(before)
    after.tracks[0].controls["mute"] = control(False)
    record = make_undo_record(cmd, before, after, plan)
    assert record.values == [UndoValue(REF, "mute", True)]
    assert planned_values(plan_command(command("undo"), after, record)) == {(REF, "mute"): True}


def test_exclusive_undo_records_all_and_only_actual_changed_solos():
    before = exclusive_snapshot()
    cmd = command("solo", enabled=True, mode="exclusive")
    plan = plan_command(cmd, before)
    after = deepcopy(before)
    after.tracks[0].controls["solo"] = control(True, automation="nonautomatable")
    after.tracks[1].controls["solo"] = control(False, automation="nonautomatable")
    record = make_undo_record(cmd, before, after, plan)
    assert record.values == [UndoValue(REF, "solo", False), UndoValue(OTHER, "solo", True)]
    assert planned_values(plan_command(command("undo"), after, record)) == {
        (REF, "solo"): False,
        (OTHER, "solo"): True,
    }
    after.tracks[1].controls["solo"].available = False
    refused = plan_command(command("undo"), after, record)
    assert refused.rejected and not refused.writes


@pytest.mark.parametrize(
    "invalidate", ["automation", "recording", "deleted", "reconnect", "capability"]
)
def test_undo_rechecks_current_guards_and_identities(invalidate):
    _, current, record = volume_record()
    if invalidate == "automation":
        current.tracks[0].controls["volume"].automation = "overridden"
    elif invalidate == "recording":
        current.recording = True
    elif invalidate == "deleted":
        current.tracks[0].ref = TargetRef("session", "replacement")
    elif invalidate == "reconnect":
        record.session_id = "old-session"
    else:
        current.tracks[0].controls["volume"].available = None
    plan = plan_command(command("undo"), current, record)
    assert plan.rejected and not plan.writes


def test_tempo_undo_rechecks_external_governance():
    snapshot = state()
    snapshot.tempo_governed = True
    record = UndoRecord("session", str(uuid4()), [UndoValue(None, "tempo", 110.0)])
    plan = plan_command(command("undo"), snapshot, record)
    assert plan.rejected and not plan.writes


def test_failed_readback_or_preservation_does_not_create_undo_record():
    before = state()
    cmd = command()
    plan = plan_command(cmd, before)
    after = deepcopy(before)
    after.tracks[0].controls["volume"].raw = 0.7
    after.tracks[0].controls["volume"].value = -8.0
    assert make_undo_record(cmd, before, after, plan) is None
    after.tracks[0].controls["volume"].value = -9.0
    after.tracks[0].controls["mute"] = control(True)
    assert make_undo_record(cmd, before, after, plan) is None


def test_partial_exclusive_solo_does_not_create_successful_record():
    before = exclusive_snapshot()
    cmd = command("solo", enabled=True, mode="exclusive")
    plan = plan_command(cmd, before)
    after = deepcopy(before)
    after.tracks[0].controls["solo"] = control(True, automation="nonautomatable")
    assert make_undo_record(cmd, before, after, plan) is None


def test_noops_and_transport_do_not_replace_engine_undo_record():
    snapshot = state()
    for cmd in (
        command("mute", enabled=False),
        command("play"),
        command("stop"),
        command("restart"),
    ):
        plan = plan_command(cmd, snapshot)
        assert make_undo_record(cmd, snapshot, snapshot, plan) is None


def test_empty_or_invalid_raw_undo_records_are_rejected():
    for record in (
        None,
        UndoRecord("session", str(uuid4()), []),
        UndoRecord("session", str(uuid4()), [UndoValue(REF, "arbitrary.path", 0)]),
        UndoRecord("session", str(uuid4()), [UndoValue(REF, "volume", float("nan"))]),
    ):
        plan = plan_command(command("undo"), state(), record)
        assert plan.rejected and not plan.writes


@pytest.mark.parametrize(
    "magnitude,expected", [("slight", 125.0), ("default", 130.0), ("large", 140.0)]
)
def test_tempo_uses_fixed_bpm_presets(magnitude, expected):
    plan = plan_command(command("tempo", magnitude=magnitude), state())
    assert planned_values(plan) == {(None, "tempo"): expected}


def test_exact_relative_changes_compute_from_current_not_prompt_state():
    snapshot = state()
    cmd = command(mode="relative", amount=2.25)
    snapshot.tracks[0].controls["volume"].value = -15.5
    assert planned_values(plan_command(cmd, snapshot)) == {(REF, "volume"): -13.25}
    snapshot.tempo.value = 127.5
    cmd = command("tempo", mode="relative", amount=2.75, direction="decrease")
    assert planned_values(plan_command(cmd, snapshot)) == {(None, "tempo"): 124.75}


def test_additive_solo_readback_cannot_hide_native_exclusive_side_effect():
    before = state()
    before.tracks.append(track(OTHER, solo=True))
    cmd = command("solo", enabled=True, mode="additive")
    plan = plan_command(cmd, before)
    assert preserved_values(plan)[OTHER, "solo"] is True
    after = deepcopy(before)
    after.tracks[0].controls["solo"] = control(True, automation="nonautomatable")
    after.tracks[1].controls["solo"] = control(False, automation="nonautomatable")
    assert make_undo_record(cmd, before, after, plan) is None


def test_solo_undo_preserves_manual_solos_not_part_of_saved_action():
    snapshot = state()
    snapshot.tracks[0].controls["solo"] = control(True, automation="nonautomatable")
    snapshot.tracks.append(track(OTHER, solo=True))
    record = UndoRecord("session", str(uuid4()), [UndoValue(REF, "solo", False)])
    plan = plan_command(command("undo"), snapshot, record)
    assert planned_values(plan) == {(REF, "solo"): False}
    assert preserved_values(plan)[OTHER, "solo"] is True


def test_unmute_preserves_observed_raw_fader_when_db_mapping_unavailable():
    snapshot = state()
    snapshot.tracks[0].controls["mute"] = control(True)
    snapshot.tracks[0].controls["volume"].available = False
    snapshot.tracks[0].controls["volume"].value = None
    plan = plan_command(command(), snapshot)
    assert planned_values(plan) == {(REF, "mute"): False}
    assert preserved_values(plan)[REF, "volume"] == 0.63


def test_unknown_preservation_readback_blocks_numeric_fader_change():
    snapshot = state()
    snapshot.tracks[0].controls["mute"].raw = None
    plan = plan_command(command(mode="absolute", amount=-6.0, direction=None), snapshot)
    assert plan.rejected and not plan.writes


def test_unrepresentable_numeric_quantity_is_refused_not_an_executor_crash():
    plan = plan_command(command(mode="relative", amount=10**400), state())
    assert plan.rejected and not plan.writes


@pytest.mark.parametrize("amount", [-100.0, -70.0])
def test_finite_volume_below_native_floor_is_rejected_without_writes(amount):
    plan = plan_command(command(mode="absolute", amount=amount, direction=None), state())
    assert plan.rejected
    assert not plan.writes


def test_missing_finite_volume_floor_fails_closed():
    snapshot = state()
    snapshot.tracks[0].controls["volume"].finite_floor = None
    plan = plan_command(command(), snapshot)
    assert plan.rejected
    assert not plan.writes
