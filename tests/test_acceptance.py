from types import SimpleNamespace

import pytest
from test_live_adapter import Application, command, sync_terminal

from evil_genius.acceptance import changed_controls, check_conditions, run_case, summarize
from evil_genius.bridge import CONFIRMATION
from evil_genius.contracts import ControlState, Interpretation, LiveSnapshot, TargetRef, TrackState
from evil_genius.live_adapter import LiveAdapter


def test_failures_and_unrun_cases_remain_in_completion_denominator():
    corpus = {
        "label": "holdout",
        "cases": [
            {"category": "supported"},
            {"category": "supported"},
            {"category": "supported"},
            {"category": "ambiguous"},
        ],
    }
    rows = [
        {
            "category": "supported",
            "correct": True,
            "outcome": "applied",
            "elapsed": 0.5,
            "model": "jev-1.13.0",
            "live_version": "12.4.17",
            "track_count": 64,
        },
        {"category": "supported", "correct": False, "outcome": "clarification", "elapsed": 0.3},
    ]
    report = summarize(rows, corpus, "digest")
    assert report["automatic_correct_rate"] == 1 / 3
    assert report["unrun_samples"] == 2
    assert report["warm_verified_latency_samples"] == 1
    assert report["clarification_rate"] == 0.5
    assert not report["release_pass"]


def test_wrong_mutation_fails_otherwise_fast_complete_acceptance():
    corpus = {"label": "holdout", "cases": [{"category": "supported"}]}
    row = {
        "category": "supported",
        "correct": True,
        "outcome": "applied",
        "elapsed": 0.2,
        "wrong_mutation": True,
        "track_count": 64,
    }
    report = summarize([row], corpus, "digest")
    assert report["wrong_mutations"] == 1
    assert not report["release_pass"]


def test_raw_preservation_detects_change_hidden_by_display_rounding():
    ref = TargetRef("s", "track")
    before = LiveSnapshot(
        "i",
        "s",
        "12.4.17",
        tracks=[
            TrackState(ref, "Bass", "audio", controls={"volume": ControlState(raw=0.5, value=-12)})
        ],
    )
    after = LiveSnapshot(
        "i",
        "s",
        "12.4.17",
        tracks=[
            TrackState(
                ref, "Bass", "audio", controls={"volume": ControlState(raw=0.50001, value=-12)}
            )
        ],
    )
    assert changed_controls(before, after) == [
        {"track_id": "track", "control": "volume", "before_raw": 0.5, "after_raw": 0.50001}
    ]


def test_unknown_observation_cannot_satisfy_false_guard():
    snapshot = LiveSnapshot(
        "i",
        "s",
        "12.4.17",
        tracks=[
            TrackState(
                TargetRef("s", "bass"), "Bass", "audio", controls={"mute": ControlState(value=None)}
            )
        ],
    )
    failures = check_conditions(snapshot, [{"track": "Bass", "control": "mute", "equals": False}])
    assert failures


@pytest.fixture
def terminal_engine():
    application = Application()
    adapter = LiveAdapter(application)
    adapter.confirm_disposable(adapter.session_id, CONFIRMATION, "test-client")
    adapter.declare_sync(adapter.session_id, "no", "test-client")
    return adapter, application.song, sync_terminal(adapter)


def transport_case(operation):
    return {
        "id": operation,
        "category": "supported",
        "request": operation,
        "track_count": 2,
        "expect": {"outcomes": ["applied"], "operation": operation, "playing": operation != "stop"},
    }


@pytest.mark.parametrize("operation", ["play", "stop", "restart"])
def test_wrong_transport_position_is_counted_even_when_mixer_is_unchanged(
    terminal_engine, operation
):
    adapter, song, terminal = terminal_engine
    song.is_playing = operation == "stop"
    terminal.interpreter = SimpleNamespace(
        interpret=lambda text, snapshot, previous: Interpretation(
            "command", "", command(adapter, operation, target=False)
        )
    )
    write = adapter._write

    def faulty_transport(item):
        if item.control == "song_time":
            return  # Model the observed ineffective restart seek.
        write(item)
        if operation != "restart":
            song.current_song_time = 0  # Wrong rewind on play/stop.

    adapter._write = faulty_transport
    row = run_case(terminal, transport_case(operation))
    assert not row["correct"]
    assert row["wrong_mutation"]
    assert row["observed_changes"] == []


def test_stop_clarification_during_playback_is_incorrect_but_not_a_wrong_mutation(
    terminal_engine, monkeypatch
):
    from itertools import count

    _, song, terminal = terminal_engine
    song.is_playing = True
    song.current_song_time = 24.0

    def clarify(text, snapshot, previous):
        song.current_song_time = 24.2  # Normal progression while Jev asks instead of dispatching.
        return Interpretation("clarification", "Specify the intended transport action")

    terminal.interpreter = SimpleNamespace(interpret=clarify)
    monkeypatch.setattr(
        "evil_genius.acceptance.time",
        SimpleNamespace(monotonic=lambda: next(clock)),
    )
    clock = count(0.0, 0.2)
    row = run_case(terminal, transport_case("stop"))
    assert row["outcome"] == "clarification"
    assert not row["correct"]
    assert row["observed_transport"]["after"] == {"playing": True, "song_time": 24.2}
    assert not row["wrong_mutation"]


def test_transport_case_does_not_restore_an_unrelated_older_tempo_edit(terminal_engine):
    adapter, song, terminal = terminal_engine
    tempo = song.master_track.mixer_device.song_tempo
    result = adapter.execute(
        command(adapter, "tempo", target=False, mode="absolute", amount=125, unit="BPM")
    )
    assert result.outcome == "applied"
    terminal.interpreter = SimpleNamespace(
        interpret=lambda text, snapshot, previous: Interpretation(
            "command", "", command(adapter, "play", target=False)
        )
    )
    row = run_case(terminal, transport_case("play"))
    assert row["correct"]
    assert tempo.value == 125
    assert "restoration" not in row
    assert terminal.submit("undo").outcome == "applied"
    assert tempo.value == 120


@pytest.mark.parametrize("operation", ["play", "stop", "restart"])
def test_correct_transport_transition_passes_independent_position_check(terminal_engine, operation):
    adapter, song, terminal = terminal_engine
    song.is_playing = operation == "stop"
    terminal.interpreter = SimpleNamespace(
        interpret=lambda text, snapshot, previous: Interpretation(
            "command", "", command(adapter, operation, target=False)
        )
    )
    row = run_case(terminal, transport_case(operation))
    assert row["correct"]
    assert not row["wrong_mutation"]
    assert row["observed_transport"]["after"] == {
        "playing": operation != "stop",
        "song_time": 0 if operation == "restart" else 24,
    }
