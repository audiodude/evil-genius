import pytest

from evil_genius.contracts import (
    Change,
    Choice,
    Command,
    ControlState,
    ExecutionResult,
    Interpretation,
    LiveSnapshot,
    TargetRef,
    TrackState,
)
from evil_genius.terminal import Terminal


class StatefulBridge:
    def __init__(self):
        self.ref = TargetRef("session", "bass-id")
        self.state = LiveSnapshot(
            "instance",
            "session",
            "12.4.17",
            ready=True,
            tracks=[TrackState(self.ref, "Bass", "audio", eligible=True)],
        )
        self.sent = []
        self.results = {}
        self.lose_ack = False
        self.lose_reconciliation = False

    def snapshot(self):
        return self.state

    def execute(self, command):
        self.sent.append(command)
        result = ExecutionResult(
            command.request_id,
            command.session_id,
            "applied",
            "verified",
            operation=command.operation,
            target=command.target,
            snapshot=self.state,
        )
        self.results[command.request_id] = result
        if self.lose_ack:
            raise TimeoutError()
        return result

    def reconcile(self, request_id):
        if self.lose_reconciliation:
            raise TimeoutError()
        return self.results[request_id]


class ScriptedInterpretation:
    def __init__(self, decision):
        self.decision = decision
        self.previous = []

    def interpret(self, text, snapshot, previous_target=None):
        self.previous.append(previous_target)
        return self.decision


def command(bridge, request_id="one", operation="mute", target=True):
    return Command(
        request_id,
        bridge.state.session_id,
        operation,
        bridge.ref if target else None,
        enabled=True if operation == "mute" else None,
    )


def make_terminal():
    bridge = StatefulBridge()
    interpreter = ScriptedInterpretation(Interpretation("command", "", command(bridge)))
    return Terminal(bridge, interpreter), bridge, interpreter


def test_previous_target_survives_transport_and_failed_interpretation():
    terminal, bridge, interpreter = make_terminal()
    terminal.submit("mute Bass")
    bridge.state.capabilities["sync_declaration"] = "no"
    interpreter.decision = Interpretation("command", "", command(bridge, "two", "play", False))
    assert terminal.submit("play").outcome == "applied"
    interpreter.decision = Interpretation("rejected", "unsupported")
    terminal.submit("make it purple")
    terminal.submit("turn it down")
    assert interpreter.previous[-1] == bridge.ref
    assert terminal.previous_target == bridge.ref


def test_session_reconnect_and_deleted_previous_target_are_cleared():
    terminal, bridge, interpreter = make_terminal()
    terminal.submit("mute Bass")
    bridge.state = LiveSnapshot("new-instance", "new-session", "12.4.17", ready=True)
    interpreter.decision = Interpretation("clarification", "Which track?")
    terminal.submit("turn it down")
    assert interpreter.previous[-1] is None
    assert terminal.previous_target is None


def test_numbered_choice_cannot_redirect_after_replacement():
    terminal, bridge, interpreter = make_terminal()
    interpreter.decision = Interpretation(
        "clarification", "Which bass?", choices=[Choice("Bass", command=command(bridge))]
    )
    terminal.submit("mute bass")
    bridge.state.tracks = [
        TrackState(TargetRef("session", "replacement"), "Bass", "audio", eligible=True)
    ]
    turn = terminal.submit("1")
    assert turn.outcome == "rejected"
    assert not bridge.sent


def test_numbered_choice_survives_reordering_not_session_change():
    terminal, bridge, interpreter = make_terminal()
    other = TrackState(TargetRef("session", "drums"), "Drums", "audio", eligible=True)
    bridge.state.tracks.append(other)
    interpreter.decision = Interpretation(
        "clarification", "Which?", choices=[Choice("Bass", command=command(bridge))]
    )
    terminal.submit("mute bass")
    bridge.state.tracks.reverse()
    assert terminal.submit("1").outcome == "applied"
    assert bridge.sent[0].target == bridge.ref


def test_new_command_cancels_pending_clarification():
    terminal, bridge, interpreter = make_terminal()
    interpreter.decision = Interpretation(
        "clarification", "Which?", choices=[Choice("Bass", command=command(bridge))]
    )
    terminal.submit("mute bass")
    terminal.submit("status")
    assert terminal.submit("1").outcome == "rejected"
    assert not bridge.sent


def test_lost_ack_reconciles_without_replay():
    terminal, bridge, _ = make_terminal()
    bridge.lose_ack = True
    assert terminal.submit("mute Bass").outcome == "applied"
    assert len(bridge.sent) == 1
    assert terminal.unresolved is None


def test_uncertainty_blocks_commands_but_not_read_only_tools():
    terminal, bridge, _ = make_terminal()
    bridge.lose_ack = bridge.lose_reconciliation = True
    assert terminal.submit("mute Bass").outcome == "unverified"
    assert terminal.submit("mute Bass").outcome == "unverified"
    assert terminal.submit("status").outcome == "utility"
    assert terminal.submit("tracks").outcome == "utility"
    assert len(bridge.sent) == 1
    bridge.lose_reconciliation = False
    assert terminal.submit("reconcile").outcome == "applied"
    assert terminal.unresolved is None


def test_utility_stays_available_without_bridge():
    terminal, bridge, _ = make_terminal()

    def unavailable():
        raise ConnectionError()

    bridge.snapshot = unavailable
    assert terminal.submit("help").outcome == "utility"
    assert "Disconnected" in terminal.submit("status").text


def test_result_reports_observed_values_and_muted_condition():
    terminal, bridge, interpreter = make_terminal()
    bridge.state.tracks[0].controls["mute"] = ControlState(value=True)
    result = ExecutionResult(
        "one",
        "session",
        "applied",
        "fader verified",
        "volume",
        bridge.ref,
        changes=[Change(bridge.ref, "volume", -12, -6, "dB")],
        snapshot=bridge.state,
    )
    bridge.execute = lambda cmd: result
    interpreter.decision = Interpretation("command", "", command(bridge, operation="volume"))
    turn = terminal.submit("raise Bass by 6 dB")
    assert "-12 dB → -6 dB" in turn.text
    assert "Target remains muted" in turn.text


@pytest.mark.parametrize(
    ("position", "reason", "session", "recording", "expected"),
    [
        (2.1, "Song-position transition was not verified", "session", False, "applied"),
        (4.0, "Song-position transition was not verified", "session", False, "unverified"),
        (16.4, "Song-position transition was not verified", "session", False, "unverified"),
        (2.1, "Native mutation/readback failed (RuntimeError)", "session", False, "unverified"),
        (2.1, "Song-position transition was not verified", "replacement", False, "unverified"),
        (2.1, "Song-position transition was not verified", "session", True, "unverified"),
    ],
)
def test_restart_confirmation_needs_safe_observed_transition(
    monkeypatch, position, reason, session, recording, expected
):
    from dataclasses import replace
    from itertools import count
    from types import SimpleNamespace

    clock = count(10.0, 1.2)
    monkeypatch.setattr(
        "evil_genius.terminal.time", SimpleNamespace(perf_counter=lambda: next(clock))
    )
    terminal, bridge, interpreter = make_terminal()
    bridge.state.playing = False
    bridge.state.song_time = 16.3
    bridge.state.recording = False
    bridge.state.tempo = ControlState(value=120.0)
    bridge.state.capabilities["sync_declaration"] = "no"
    interpreter.decision = Interpretation(
        "command", "", command(bridge, "restart", "restart", False)
    )

    def observed(position, reconciled):
        snapshot = replace(
            bridge.state,
            session_id=session,
            playing=True,
            song_time=position,
            recording=recording,
            capabilities={"unresolved_request_id": None if reconciled else "restart"},
        )
        return ExecutionResult(
            "restart",
            "session",
            "unverified",
            reason,
            "restart",
            partial_effects=[
                Change(None, "playing", False, True, "bool"),
                Change(None, "song_time", 16.3, position, "beats"),
            ],
            snapshot=snapshot,
            reconciled=reconciled,
        )

    bridge.execute = lambda request: observed(0.53, False)
    bridge.reconcile = lambda request_id: observed(position, True)
    turn = terminal.submit("restart the song")
    assert turn.outcome == expected
    if expected == "applied":
        assert "native timing acknowledgement was unverified" in turn.text
        assert [(change.control, change.after) for change in turn.result.changes] == [
            ("playing", True),
            ("song_time", position),
        ]
    else:
        assert turn.result.outcome == "unverified"
