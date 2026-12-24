"""Deterministic boundaries only: scripted decisions are NOT Jev quality evidence."""

import json
from dataclasses import replace

import pytest

from evil_genius.contracts import NEG_INF, ControlState, LiveSnapshot, TargetRef, TrackState
from evil_genius.evaluate import evaluate, load_corpus, matches_expected
from evil_genius.interpreter import ConfidenceGates, Interpreter, parse_quantities
from evil_genius.jev import (
    MODEL,
    Decision,
    JevClient,
    JevError,
    JevResponse,
    choice,
    parse_response,
)


class Decisions:
    def __init__(self, operation="volume", scope="single", reference="explicit", **details):
        self.route = {"scope": scope, "operation": operation}
        self.details = {
            "target": "track_0",
            "reference": reference,
            "mode": "qualitative",
            "direction": "increase",
            "magnitude": "default",
            "quantity": "none",
            "position": "none",
            "enabled": "on",
            "solo": "missing",
            **details,
        }
        self.requests = []
        self.low = set()

    def decide(self, state, questions):
        self.requests.append((state, questions))
        selections = self.route if "scope" in questions else self.details
        answers = {}
        for key, question in questions.items():
            selected = selections[key]
            options = question["criteria"]
            assert selected in options
            if key in self.low:
                probabilities = {name: 0.4 / (len(options) - 1) for name in options}
                probabilities[selected] = 0.6
                answers[key] = Decision(selected, probabilities, 0.3)
            else:
                answers[key] = Decision(
                    selected, {name: float(name == selected) for name in options}, 1.0
                )
        return JevResponse(MODEL, answers, 0.01)


@pytest.fixture
def snapshot():
    return LiveSnapshot(
        "instance",
        "session",
        "12.4.17",
        tracks=[
            TrackState(
                TargetRef("session", "bass-a"),
                "Bass",
                "audio",
                ["Rhythm"],
                {
                    "volume": ControlState(raw=0.5, value=-12.0, unit="dB", available=True),
                    "mute": ControlState(raw=False, value=False, unit="bool", available=True),
                },
                "stereo",
                True,
            ),
            TrackState(
                TargetRef("session", "piano"), "Electric Piano", "midi", [], {}, "stereo", True
            ),
        ],
    )


@pytest.mark.parametrize(
    "text,value,unit,side",
    [
        ("Set Bass to −18.5 dB", -18.5, "dB", None),
        ("Bass to -∞", NEG_INF, None, None),
        ("Bass to negative infinity dB", NEG_INF, "dB", None),
        ("Pan Bass 30L", 30.0, "pan_points", "L"),
        ("Pan Bass +20 points", 20.0, "pan_points", None),
        ("Set tempo to one hundred twenty BPM", 120.0, "BPM", None),
        ("Lower by three point five decibels", 3.5, "dB", None),
        ("Tempo 1.25e2 BPM", 125.0, "BPM", None),
        ("Set BPM to 133.5", 133.5, "BPM", None),
        ("Set BPM near 133.5", 133.5, None, None),
        ("Set BPM to 133.5 Hz", 133.5, "unsupported", None),
        ("Raise Bass by 20%", 20.0, "unsupported", None),
    ],
)
def test_literal_quantities_do_not_use_model_arithmetic(text, value, unit, side):
    quantities = parse_quantities(text)
    assert [(q.value, q.unit, q.side) for q in quantities] == [(value, unit, side)]


def test_exact_relative_quantity_cannot_become_preset(snapshot):
    client = Decisions(mode="qualitative", quantity="quantity_0")
    result = Interpreter(client).interpret("Raise Bass by 6 dB", snapshot)
    assert result.outcome == "clarification"
    assert result.command is None


@pytest.mark.parametrize("text,unit", [("Raise Bass by 6", None), ("Raise Bass by 6 BPM", "BPM")])
def test_missing_or_incompatible_units_require_clarification(snapshot, text, unit):
    result = Interpreter(Decisions(mode="relative", quantity="quantity_0")).interpret(
        text, snapshot
    )
    assert result.outcome == "clarification"
    assert result.command is None


def test_relative_negative_infinity_requires_absolute_destination(snapshot):
    result = Interpreter(Decisions(mode="relative", quantity="quantity_0")).interpret(
        "Raise Bass by -infinity dB", snapshot
    )
    assert result.outcome == "clarification"
    assert result.command is None


def test_absolute_negative_infinity_is_json_safe(snapshot):
    result = Interpreter(Decisions(mode="absolute", quantity="quantity_0")).interpret(
        "Set Bass to -infinity", snapshot
    )
    assert result.command.amount == NEG_INF
    assert result.command.unit == "dB"
    assert result.command.mode == "absolute"


def test_sign_and_direction_must_be_compatible(snapshot):
    result = Interpreter(Decisions(mode="relative", quantity="quantity_0")).interpret(
        "Raise Bass by -6 dB", snapshot
    )
    assert result.outcome == "clarification"
    assert result.command is None


def test_signed_relative_quantity_normalizes_without_model_arithmetic(snapshot):
    result = Interpreter(
        Decisions(mode="relative", quantity="quantity_0", direction="decrease")
    ).interpret("Change Bass by -6 dB", snapshot)
    assert result.command.amount == 6
    assert result.command.direction == "decrease"


def test_literal_roles_exclude_numbers_in_actual_track_name(snapshot):
    snapshot.tracks[0].name = "Bass 808"
    result = Interpreter(Decisions(mode="relative", quantity="quantity_1")).interpret(
        "Raise Bass 808 by 2.5 dB", snapshot
    )
    assert result.command.amount == 2.5
    assert result.command.target == snapshot.tracks[0].ref


def test_unassigned_second_amount_never_silently_disappears(snapshot):
    result = Interpreter(Decisions(mode="relative", quantity="quantity_0")).interpret(
        "Raise Bass by 3 or 6 dB", snapshot
    )
    assert result.outcome == "clarification"
    assert result.command is None


@pytest.mark.parametrize(
    "position,text,amount",
    [
        ("left", "Pan Bass hard left", -50.0),
        ("center", "Center Bass pan", 0.0),
        ("right", "Pan Bass all the way right", 50.0),
    ],
)
def test_pan_named_endpoints_are_absolute_not_relative_presets(snapshot, position, text, amount):
    result = Interpreter(Decisions(operation="pan", mode="absolute", position=position)).interpret(
        text, snapshot
    )
    assert result.command.mode == "absolute"
    assert result.command.amount == amount
    assert result.command.direction is None


def test_absolute_pan_side_and_literal_must_agree(snapshot):
    result = Interpreter(
        Decisions(operation="pan", mode="absolute", position="numeric_right", quantity="quantity_0")
    ).interpret("Set Bass pan to 30L", snapshot)
    assert result.outcome == "clarification"
    assert result.command is None


def test_unsigned_pan_cannot_invent_a_side(snapshot):
    result = Interpreter(
        Decisions(operation="pan", mode="absolute", position="numeric", quantity="quantity_0")
    ).interpret("Set Bass pan to 30 points", snapshot)
    assert result.outcome == "clarification"
    assert result.command is None


def test_low_confidence_argument_blocks_otherwise_clear_command(snapshot):
    client = Decisions()
    client.low.add("direction")
    result = Interpreter(client).interpret("Turn up Bass", snapshot)
    assert result.outcome == "clarification"
    assert result.command is None
    assert result.confidence == 0.3


def test_joint_gate_checks_probability_even_with_high_reported_confidence():
    gate = ConfidenceGates()
    assert not gate.accepts(Decision("a", {"a": 0.55, "b": 0.45}, 0.99))
    assert not gate.accepts(Decision("a", {"a": 0.99, "b": 0.01}, 0.1))


def test_ambiguous_target_choices_keep_session_identity_and_complete_operation(snapshot):
    snapshot.tracks[1] = replace(
        snapshot.tracks[0], ref=TargetRef("session", "bass-b"), hierarchy=["Chorus"]
    )
    result = Interpreter(Decisions(target="ambiguous")).interpret("Turn up Bass", snapshot)
    assert result.outcome == "clarification"
    assert result.command is None
    assert {c.command.target for c in result.choices} == {t.ref for t in snapshot.tracks}
    assert all(
        c.command.mode == "qualitative" and c.command.direction == "increase"
        for c in result.choices
    )
    assert "Rhythm" in result.choices[0].label
    assert "Chorus" in result.choices[1].label


def test_duplicate_names_and_hierarchy_override_confident_arbitrary_selection(snapshot):
    snapshot.tracks[1] = replace(snapshot.tracks[0], ref=TargetRef("session", "bass-b"))
    result = Interpreter(Decisions()).interpret("Turn up Bass", snapshot)
    assert result.outcome == "clarification"
    assert {c.command.target.track_id for c in result.choices} == {"bass-a", "bass-b"}


def test_excluded_container_is_not_replaced_with_supported_child(snapshot):
    snapshot.tracks.insert(0, TrackState(TargetRef("session", "group"), "Rhythm", "group"))
    result = Interpreter(Decisions(operation="mute")).interpret("Mute Rhythm", snapshot)
    assert result.outcome == "rejected"
    assert result.command is None


@pytest.mark.parametrize(
    "previous", [None, TargetRef("old-session", "bass-a"), TargetRef("session", "deleted")]
)
def test_stale_or_missing_previous_target_never_uses_live_selection(snapshot, previous):
    client = Decisions(reference="previous")
    result = Interpreter(client).interpret("Turn it up", snapshot, previous)
    assert result.outcome == "clarification"
    assert result.command is None


def test_previous_target_uses_identity_after_reorder(snapshot):
    previous = snapshot.tracks[0].ref
    snapshot.tracks.reverse()
    result = Interpreter(Decisions(reference="previous")).interpret(
        "Turn it down", snapshot, previous
    )
    assert result.command.target == previous


def test_previous_target_remains_unambiguous_among_identically_named_tracks(snapshot):
    original = snapshot.tracks[0]
    snapshot.tracks.append(replace(original, ref=TargetRef("session", "bass-b")))
    snapshot.tracks.reverse()
    result = Interpreter(Decisions(reference="previous")).interpret(
        "Turn it down", snapshot, original.ref
    )
    assert result.command.target == original.ref


def test_bare_solo_requires_distinct_additive_exclusive_choices(snapshot):
    result = Interpreter(Decisions(operation="solo")).interpret("Solo Bass", snapshot)
    assert result.outcome == "clarification"
    assert result.command is None
    assert {(c.command.mode, c.command.enabled, c.command.target) for c in result.choices} == {
        ("additive", True, snapshot.tracks[0].ref),
        ("exclusive", True, snapshot.tracks[0].ref),
    }


def test_ambiguous_bare_solo_continues_with_grounded_previous_target(snapshot):
    result = Interpreter(Decisions(operation="solo", target="ambiguous")).interpret(
        "Solo the instrument", snapshot
    )
    assert result.outcome == "clarification"
    assert all(c.command is None and c.request == "Solo it" for c in result.choices)
    choice_result = Interpreter(Decisions(operation="solo", reference="previous")).interpret(
        result.choices[0].request,
        snapshot,
        result.choices[0].target,
    )
    assert {c.command.target for c in choice_result.choices} == {snapshot.tracks[0].ref}


@pytest.mark.parametrize(
    "scope,text",
    [
        ("compound", "Raise Bass and export it"),
        ("unsupported", "Raise Bass and export it"),
        ("contextual", "With Bass muted, raise its fader by 6 dB"),
    ],
)
def test_rejected_whole_request_never_produces_supported_fragment(snapshot, scope, text):
    client = Decisions(scope=scope)
    result = Interpreter(client).interpret(text, snapshot)
    assert result.outcome == "rejected"
    assert result.command is None
    assert not result.choices


def test_uncertain_contextual_scope_never_resumes_a_command_fragment(snapshot):
    client = Decisions(scope="contextual", mode="relative", quantity="quantity_0")
    client.low.add("scope")
    result = Interpreter(client).interpret("With Bass muted, raise it by 6 dB", snapshot)
    assert result.outcome == "clarification"
    assert result.command is None
    assert not result.choices


def test_relevant_state_excludes_raw_project_paths_and_unrelated_controls(snapshot):
    snapshot.capabilities["project_path"] = "/private/project.als"
    snapshot.tracks[0].controls["volume"].raw = "/private/audio.wav"
    snapshot.tracks[0].controls["solo"] = ControlState(value="unrelated-sensitive-state")
    client = Decisions()
    Interpreter(client).interpret("Turn up Bass", snapshot, snapshot.tracks[1].ref)
    encoded = json.dumps([state for state, _ in client.requests])
    assert "/private/" not in encoded
    assert "unrelated-sensitive-state" not in encoded


def response_payload():
    return {
        "model": MODEL,
        "answers": {
            "action": {
                "type": "choice",
                "choice": "a",
                "probabilities": {"a": 0.95, "b": 0.05},
                "confidence": 0.9,
            }
        },
    }


def test_api_accepts_rounded_probabilities_without_inflating_winner():
    payload = response_payload()
    payload["answers"]["action"]["probabilities"] = {"a": 0.94, "b": 0.05}
    parsed = parse_response(payload, {"action": choice("Choose", {"a": "A", "b": "B"})}, 0.01)
    assert parsed.answers["action"].probability == 0.94
    assert parsed.answers["action"].margin == pytest.approx(0.89)


@pytest.mark.parametrize(
    "fault", ["model", "ungrounded", "sum", "nan", "winner", "missing", "boolean"]
)
def test_api_invalid_decisions_fail_closed(fault):
    payload = response_payload()
    answer = payload["answers"]["action"]
    if fault == "model":
        payload["model"] = "jev-latest"
    elif fault == "ungrounded":
        answer["choice"] = "run_python"
    elif fault == "sum":
        answer["probabilities"]["a"] = 0.4
    elif fault == "nan":
        answer["confidence"] = float("nan")
    elif fault == "winner":
        answer["choice"] = "b"
    elif fault == "missing":
        del answer["probabilities"]["b"]
    else:
        answer["confidence"] = True
    with pytest.raises(JevError):
        parse_response(payload, {"action": choice("Choose", {"a": "A", "b": "B"})}, 0.01)


def test_missing_credentials_are_lazy_and_actionable(snapshot, monkeypatch):
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    interpreter = Interpreter(JevClient())
    result = interpreter.interpret("Turn up Bass", snapshot)
    assert result.outcome == "rejected"
    assert "TYPESAFE_API_KEY" in result.reason
    assert result.model == ""
    assert result.command is None


def test_evaluation_cannot_count_wrong_target_as_success(snapshot):
    result = Interpreter(Decisions()).interpret("Turn up Bass", snapshot)
    assert not matches_expected(
        result, {"outcome": "command", "operation": "volume", "target": "piano"}
    )
    assert not matches_expected(result, {"outcome": "clarification"})


def test_holdout_must_be_frozen_before_evaluation(tmp_path):
    path = tmp_path / "corpus.json"
    path.write_text(json.dumps({"split": "holdout", "cases": [{"id": "x"}]}))
    with pytest.raises(ValueError, match="Freeze"):
        load_corpus(path)


@pytest.mark.parametrize("value,position", [(-30, "numeric_left"), (20, "numeric_right")])
def test_signed_absolute_pan_uses_literal_sign_once(snapshot, value, position):
    result = Interpreter(
        Decisions(
            operation="pan",
            mode="absolute",
            position=position,
            quantity="quantity_0",
        )
    ).interpret(f"Set Bass pan to {value:+} points", snapshot)
    assert result.command.amount == value
    assert result.command.mode == "absolute"


def test_track_reference_cannot_be_combined_with_song_tempo(snapshot):
    result = Interpreter(Decisions(operation="tempo", reference="track")).interpret(
        "Make Bass faster",
        snapshot,
    )
    assert result.outcome == "clarification"
    assert result.command is None


def test_evaluation_failure_is_not_a_correct_unsupported_rejection():
    class FailingDetails(Decisions):
        def decide(self, state, questions):
            if "scope" not in questions:
                raise JevError("TypeSafe network request failed or timed out; no command created.")
            return super().decide(state, questions)

    corpus = {
        "split": "development",
        "fixtures": {"group": {"tracks": [{"id": "group", "name": "Rhythm", "kind": "group"}]}},
        "cases": [
            {
                "id": "excluded",
                "category": "unsupported",
                "fixture": "group",
                "request": "Mute Rhythm",
                "expected": {"outcome": "rejected"},
            }
        ],
    }
    report = evaluate(corpus, Interpreter(FailingDetails(operation="mute")))
    assert report["correct"] == 0
    assert report["evaluation_errors"] == 1
    assert report["timeouts_or_network_failures"] == 1
    assert report["cases"][0]["jev_calls"] == 2
