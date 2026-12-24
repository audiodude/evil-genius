"""Stateful adapter unit tests, explicitly not evidence of real Live behavior."""

import math
import time
import uuid
from types import SimpleNamespace

import pytest

from evil_genius.contracts import NEG_INF, Command, Interpretation
from evil_genius.live_adapter import LiveAdapter
from evil_genius.terminal import Terminal


class Parameter:
    def __init__(self, unit, displayed):
        self.unit = unit
        self.min = -1.0 if unit == "pan_points" else (20.0 if unit == "BPM" else 0.0)
        self.max = 1.0 if unit == "pan_points" else (999.0 if unit == "BPM" else 1.0)
        self.automation_state = 0
        self.is_enabled = True
        self.state = 0
        self.writes = 0
        self._raw = 0.0
        self.display_value = displayed
        self.writes = 0

    @property
    def value(self):
        return self._raw

    @value.setter
    def value(self, value):
        if not self.min <= value <= self.max:
            raise ValueError("out of native range")
        self.writes += 1
        self._raw = value

    @property
    def display_value(self):
        if self.unit == "dB":
            return -math.inf if self.value == 0 else -60 + 66 * math.sqrt(self.value)
        return self.value * 50 if self.unit == "pan_points" else self.value

    @display_value.setter
    def display_value(self, value):
        if self.unit == "dB":
            if value == -math.inf:
                self.value = 0
            elif not -60 < value <= 6:
                raise ValueError("out of display range")
            else:
                self.value = ((value + 60) / 66) ** 2
        elif self.unit == "pan_points":
            self.value = value / 50
        else:
            self.value = value

    def str_for_value(self, raw):
        if self.unit == "dB":
            return "-inf dB" if raw == 0 else f"{-60 + 66 * math.sqrt(raw):.2f} dB"
        if self.unit == "pan_points":
            return "C" if raw == 0 else f"{abs(raw * 50):.1f}{'L' if raw < 0 else 'R'}"
        return f"{raw:.2f} BPM"


class Track:
    def __init__(self, name, group=False, audio=True):
        self.name = name
        self.is_foldable = group
        self.has_midi_input = False
        self.has_audio_input = True
        self.has_audio_output = audio
        self.group_track = None
        self.mute = False
        self._solo = False
        self.fail_solo = False
        self.playing_slot_index = -1
        self.fired_slot_index = -1
        self.clip_slots = []
        self.mixer_device = SimpleNamespace(
            volume=Parameter("dB", -12),
            panning=Parameter("pan_points", -30),
            panning_mode=0,
            track_activator=Parameter("pan_points", 50),
            left_split_stereo=Parameter("pan_points", -50),
            right_split_stereo=Parameter("pan_points", 50),
        )

    @property
    def solo(self):
        return self._solo

    @solo.setter
    def solo(self, value):
        if self.fail_solo:
            raise RuntimeError("injected native setter failure")
        self._solo = value


class Song:
    def __init__(self):
        self.tracks = [Track("Bass"), Track("Drums"), Track("Group", group=True)]
        self.tracks[0].group_track = self.tracks[2]
        self.return_tracks = [Track("Return")]
        self.master_track = Track("Master")
        self.master_track.mixer_device.song_tempo = Parameter("BPM", 120)
        self.is_playing = False
        self.current_song_time = 24.0
        self.record_mode = False
        self.session_record = False
        self.session_record_status = 0
        self.session_automation_record = False
        self.is_counting_in = False
        self.is_ableton_link_enabled = False
        self.is_ableton_link_start_stop_sync_enabled = False
        self.tempo_follower_enabled = False

    def continue_playing(self):
        self.is_playing = True

    def stop_playing(self):
        self.is_playing = False


class Application:
    version = "12.4.17"

    def __init__(self):
        self.song = Song()

    def get_document(self):
        return self.song

    def get_version_string(self):
        return self.version

    def get_variant(self):
        return "Suite"

    def get_build_id(self):
        return "unit-test-not-Live"


@pytest.fixture
def engine():
    application = Application()
    adapter = LiveAdapter(application)
    adapter.confirm_disposable(
        adapter.session_id, "I saved my work and this is a disposable Live set", "test-client"
    )
    return adapter, application.song


def command(adapter, operation, target=True, **arguments):
    snapshot = adapter.snapshot()
    return Command(
        str(uuid.uuid4()),
        snapshot.session_id,
        operation,
        snapshot.tracks[0].ref if target else None,
        **arguments,
    )


@pytest.mark.parametrize("version", ["12.4.6", "12.4.17", "12.4.99"])
def test_stable_12_4_releases_can_edit(engine, version):
    adapter, song = engine
    adapter.application.version = version
    assert adapter.execute(command(adapter, "mute", enabled=True)).outcome == "applied"
    assert song.tracks[0].mute is True


@pytest.mark.parametrize(
    "version", ["12.4.25b4", "12.4.17 beta", "12.4", "12.40.1", "12.5.0", "13.4.1", "unknown", None]
)
def test_beta_and_other_versions_cannot_edit(engine, version):
    adapter, song = engine
    adapter.application.version = version
    assert adapter.snapshot().ready is False
    assert adapter.execute(command(adapter, "mute", enabled=True)).outcome == "rejected"
    assert song.tracks[0].mute is False


def test_native_nonlinear_volume_and_raw_undo_after_manual_edit(engine):
    adapter, song = engine
    parameter = song.tracks[0].mixer_device.volume
    original = parameter.value
    result = adapter.execute(
        command(adapter, "volume", mode="relative", amount=3, unit="dB", direction="increase")
    )
    assert result.outcome == "applied"
    assert parameter.display_value == pytest.approx(-9)
    assert result.changes[0].before == pytest.approx(-12)
    parameter.display_value = -27
    undo = adapter.execute(command(adapter, "undo", target=False))
    assert undo.outcome == "applied"
    assert parameter.value == original
    assert adapter.execute(command(adapter, "undo", target=False)).outcome == "rejected"


def test_muted_qualitative_increase_uses_activator_guard_and_preserves_fader(engine):
    adapter, song = engine
    track = song.tracks[0]
    track.mute = True
    track.mixer_device.volume.automation_state = 1
    raw = track.mixer_device.volume.value
    result = adapter.execute(
        command(adapter, "volume", mode="qualitative", direction="increase", unit="dB")
    )
    assert result.outcome == "applied"
    assert track.mute is False
    assert track.mixer_device.volume.value == raw
    track.mute = True
    track.mixer_device.track_activator.automation_state = 2
    result = adapter.execute(
        command(adapter, "volume", mode="qualitative", direction="increase", unit="dB")
    )
    assert result.outcome == "rejected"
    assert track.mute is True
    assert track.mixer_device.volume.value == raw


def test_identity_survives_reorder_not_replacement(engine):
    adapter, song = engine
    request = command(adapter, "mute", enabled=True)
    bass = song.tracks[0]
    song.tracks.reverse()
    assert adapter.execute(request).outcome == "applied"
    assert bass.mute is True
    stale = Command(str(uuid.uuid4()), request.session_id, "mute", request.target, enabled=False)
    song.tracks[song.tracks.index(bass)] = Track("Bass")
    assert adapter.execute(stale).outcome == "rejected"
    assert song.tracks[-1].mute is False


def test_deleted_native_handle_hash_collision_cannot_retarget_a_command(engine):
    adapter, song = engine

    class NativeHandle(Track):
        valid = True

        def __hash__(self):
            if not self.valid:
                raise ReferenceError("Native handle was deleted")
            return 1

        def __eq__(self, other):
            if not self.valid:
                raise RuntimeError("Native handle was deleted")
            return self is other

    original = NativeHandle("Bass")
    song.tracks[0] = original
    stale = command(adapter, "mute", enabled=True)
    original.valid = False
    replacement = NativeHandle("Bass")
    song.tracks[0] = replacement
    assert adapter.execute(stale).outcome == "rejected"
    assert replacement.mute is False
    current = command(adapter, "mute", enabled=True)
    assert current.target != stale.target
    assert adapter.execute(current).outcome == "applied"
    assert replacement.mute is True


def test_exclusive_solo_partial_failure_is_reconciled_without_replay(engine):
    adapter, song = engine
    song.tracks[1].solo = True
    song.tracks[2].solo = True
    song.return_tracks[0].solo = True
    song.tracks[1].fail_solo = True
    request = command(adapter, "solo", enabled=True, mode="exclusive")
    result = adapter.execute(request)
    assert result.outcome == "unverified"
    assert result.reconciled is False
    assert song.tracks[1].solo is True
    assert song.tracks[2].solo is True
    assert song.return_tracks[0].solo is True
    assert adapter.execute(command(adapter, "mute", enabled=True)).outcome == "rejected"
    song.tracks[1].fail_solo = False
    reconciled = adapter.reconcile(request.request_id)
    assert reconciled.outcome == "unverified"
    assert reconciled.reconciled is True
    assert reconciled.snapshot.capabilities["unresolved_request_id"] is None
    assert adapter.execute(request).outcome == "unverified"
    assert song.tracks[1].solo is True  # The failed exclusive action was not replayed.


def test_unknown_external_sync_blocks_transport_not_mixer(engine):
    adapter, song = engine
    assert adapter.snapshot().transport_governed is None
    assert adapter.execute(command(adapter, "play", target=False)).outcome == "rejected"
    assert song.is_playing is False
    assert adapter.execute(command(adapter, "mute", enabled=True)).outcome == "applied"


def test_infinity_fallback_is_exact_native_display_value(engine):
    adapter, song = engine
    parameter = song.tracks[0].mixer_device.volume
    parameter.value = parameter.min
    assert adapter.snapshot().tracks[0].controls["volume"].value == NEG_INF
    result = adapter.execute(
        command(adapter, "volume", mode="qualitative", direction="increase", unit="dB")
    )
    assert result.outcome == "applied"
    assert parameter.display_value == pytest.approx(-24)


def test_native_mapping_disagreement_refuses_fader_write(engine):
    adapter, song = engine
    parameter = song.tracks[0].mixer_device.volume
    parameter.str_for_value = lambda raw: "0.00 dB"
    original = parameter.value
    result = adapter.execute(
        command(adapter, "volume", mode="relative", amount=3, unit="dB", direction="increase")
    )
    assert result.outcome == "rejected"
    assert parameter.value == original


def test_warm_pan_mapping_revalidates_changed_native_bounds_before_writing(engine):
    adapter, song = engine
    parameter = song.tracks[0].mixer_device.panning
    parameter.value = parameter.min
    parameter.max = 2.0
    writes = parameter.writes
    result = adapter.execute(command(adapter, "pan", mode="absolute", amount=0, unit="pan_points"))
    assert result.outcome == "rejected"
    assert parameter.value == -1.0
    assert parameter.writes == writes


def test_warm_pan_mapping_does_not_validate_a_replacement_parameter(engine):
    adapter, song = engine

    class NonlinearPan(Parameter):
        def str_for_value(self, raw):
            point = -50 + 100 * ((raw + 1) / 2) ** 2
            return "C" if point == 0 else f"{abs(point):.1f}{'L' if point < 0 else 'R'}"

    replacement = NonlinearPan("pan_points", -50)
    song.tracks[0].mixer_device.panning = replacement
    result = adapter.execute(command(adapter, "pan", mode="absolute", amount=0, unit="pan_points"))
    assert result.outcome == "rejected"
    assert replacement.value == -1.0
    assert replacement.writes == 0


def test_ownership_transfer_returns_new_session_and_invalidates_prior_undo_and_refs(engine):
    adapter, song = engine
    assert adapter.execute(command(adapter, "mute", enabled=True)).outcome == "applied"
    old_request = command(adapter, "mute", enabled=False)
    old_session = adapter.session_id
    snapshot = adapter.confirm_disposable(
        old_session, "I saved my work and this is a disposable Live set", "new-client"
    )
    assert snapshot.session_id != old_session
    assert snapshot.capabilities["undo_available"] is False
    assert snapshot.capabilities["disposable_confirmed"] is True
    assert adapter.execute(old_request, client_id="new-client").outcome == "rejected"
    fresh = command(adapter, "mute", enabled=False)
    assert adapter.execute(fresh, client_id="test-client").outcome == "rejected"
    assert song.tracks[0].mute is True
    assert adapter.execute(fresh, client_id="new-client").outcome == "applied"
    assert song.tracks[0].mute is False


def test_same_request_id_does_not_repeat_relative_change(engine):
    adapter, song = engine
    request = command(adapter, "volume", mode="relative", amount=3, unit="dB", direction="increase")
    result = adapter.execute(request)
    assert result.outcome == "applied"
    parameter = song.tracks[0].mixer_device.volume
    parameter.display_value = -21
    assert adapter.execute(request) is result
    assert parameter.display_value == pytest.approx(-21)


def test_pan_native_scale_and_split_rejection_preserve_positions(engine):
    adapter, song = engine
    mixer = song.tracks[0].mixer_device
    result = adapter.execute(
        command(adapter, "pan", mode="relative", amount=50, unit="pan_points", direction="increase")
    )
    assert result.outcome == "applied"
    assert mixer.panning.value == pytest.approx(0.4)
    assert result.changes[0].after == pytest.approx(20)
    mixer.panning_mode = 1
    before = (mixer.panning.value, mixer.left_split_stereo.value, mixer.right_split_stereo.value)
    refused = adapter.execute(
        command(adapter, "pan", mode="absolute", amount=50, unit="pan_points")
    )
    assert refused.outcome == "rejected"
    assert mixer.panning_mode == 1
    assert (
        mixer.panning.value,
        mixer.left_split_stereo.value,
        mixer.right_split_stereo.value,
    ) == before


def test_undo_raw_bound_change_is_rejected_without_writing(engine):
    adapter, song = engine
    parameter = song.tracks[0].mixer_device.volume
    edited = adapter.execute(command(adapter, "volume", mode="absolute", amount=0, unit="dB"))
    assert edited.outcome == "applied"
    current, count = parameter.value, parameter.writes
    parameter.min = 0.7  # Prior -12 dB raw value is no longer within native bounds.
    result = adapter.execute(command(adapter, "undo", target=False))
    assert result.outcome == "rejected"
    assert parameter.value == current
    assert parameter.writes == count
    assert adapter.snapshot().capabilities["undo_available"] is True


def test_expired_unstarted_request_cannot_later_execute(engine):
    adapter, song = engine
    request = command(adapter, "mute", enabled=True)
    expired = adapter.cancel_unstarted(request)
    assert expired.outcome == "rejected"
    assert adapter.execute(request).outcome == "rejected"
    assert adapter.reconcile(request.request_id).outcome == "rejected"
    assert song.tracks[0].mute is False


def test_read_only_observations_preserve_owner_session_gate_and_undo(engine):
    adapter, song = engine
    assert adapter.execute(command(adapter, "mute", enabled=True)).outcome == "applied"
    session = adapter.session_id
    observed = adapter.snapshot()
    probe = adapter.probe()
    assert observed.session_id == probe["snapshot"].session_id == session
    assert probe["snapshot"].capabilities["undo_available"] is True
    assert probe["snapshot"].capabilities["disposable_confirmed"] is True
    undone = adapter.execute(command(adapter, "undo", target=False), client_id="test-client")
    assert undone.outcome == "applied"
    assert song.tracks[0].mute is False


def test_unresolved_request_blocks_ownership_transfer(engine):
    adapter, song = engine
    song.tracks[1].solo = True
    song.tracks[1].fail_solo = True
    request = command(adapter, "solo", enabled=True, mode="exclusive")
    assert adapter.execute(request, client_id="test-client").outcome == "unverified"
    session = adapter.session_id
    with pytest.raises(ValueError, match="Reconcile"):
        adapter.confirm_disposable(
            session, "I saved my work and this is a disposable Live set", "new-client"
        )
    assert adapter.session_id == session
    assert adapter.snapshot().capabilities["unresolved_request_id"] == request.request_id
    assert (
        adapter.execute(command(adapter, "mute", enabled=True), client_id="new-client").outcome
        == "rejected"
    )
    assert song.tracks[0].mute is False


def test_stale_or_unconfirmed_ownership_cannot_authorize_mutation(engine):
    adapter, song = engine
    session = adapter.session_id
    with pytest.raises(ValueError, match="Confirm"):
        adapter.confirm_disposable(session, "not the confirmation", "new-client")
    assert adapter.session_id == session
    adapter.confirm_disposable(
        session, "I saved my work and this is a disposable Live set", "new-client"
    )
    with pytest.raises(ValueError, match="Confirm"):
        adapter.confirm_disposable(
            session, "I saved my work and this is a disposable Live set", "test-client"
        )
    assert (
        adapter.execute(command(adapter, "mute", enabled=True), client_id="test-client").outcome
        == "rejected"
    )
    assert song.tracks[0].mute is False


def test_old_reconciled_partial_does_not_clear_a_new_unknown_outcome(engine):
    adapter, song = engine
    song.tracks[1].solo = True
    song.tracks[1].fail_solo = True
    first = command(adapter, "solo", enabled=True, mode="exclusive")
    assert adapter.execute(first).outcome == "unverified"
    assert adapter.reconcile(first.request_id).reconciled is True
    second = command(adapter, "solo", enabled=True, mode="exclusive")
    assert adapter.execute(second).outcome == "unverified"
    historical = adapter.reconcile(first.request_id)
    assert historical.reconciled is True
    assert historical.snapshot.capabilities["unresolved_request_id"] == second.request_id
    assert adapter.execute(command(adapter, "mute", enabled=True)).outcome == "rejected"


@pytest.mark.parametrize("mode", ["additive", "exclusive"])
def test_absent_master_solo_does_not_block_supported_solos(engine, mode):
    adapter, song = engine

    class MasterWithoutSolo(Track):
        @property
        def solo(self):
            raise RuntimeError("Master has no solo control")

    master = MasterWithoutSolo("Main")
    master.mixer_device.song_tempo = song.master_track.mixer_device.song_tempo
    song.master_track = master
    song.return_tracks[0].solo = True
    song.tracks[1].solo = True
    result = adapter.execute(command(adapter, "solo", enabled=True, mode=mode))
    assert result.outcome == "applied"
    assert song.tracks[0].solo is True
    assert song.tracks[1].solo is (mode == "additive")
    assert song.return_tracks[0].solo is True
    undo = adapter.execute(command(adapter, "undo", target=False))
    assert undo.outcome == "applied"
    assert song.tracks[0].solo is False
    assert song.tracks[1].solo is True


def test_unreadable_existing_return_solo_still_blocks_exclusive_mutation(engine):
    adapter, song = engine

    class UnreadableReturn(Track):
        @property
        def solo(self):
            raise RuntimeError("Native handle temporarily unreadable")

    song.return_tracks = [UnreadableReturn("Return")]
    result = adapter.execute(command(adapter, "solo", enabled=True, mode="exclusive"))
    assert result.outcome == "rejected"
    assert song.tracks[0].solo is False


def test_native_floor_numeric_sentinel_is_not_a_finite_fader_level(engine):
    adapter, song = engine

    class NativeFloor(Parameter):
        @Parameter.display_value.getter
        def display_value(self):
            return -70.0 if self.value == self.min else Parameter.display_value.fget(self)

    parameter = NativeFloor("dB", -12)
    song.tracks[0].mixer_device.volume = parameter
    floor = adapter.execute(command(adapter, "volume", mode="absolute", amount=NEG_INF, unit="dB"))
    assert floor.outcome == "applied"
    assert adapter.snapshot().tracks[0].controls["volume"].value == NEG_INF
    explicit = adapter.execute(
        command(adapter, "volume", mode="relative", amount=3, direction="increase", unit="dB")
    )
    assert explicit.needs_absolute
    assert parameter.value == parameter.min
    recovery = adapter.execute(
        command(adapter, "volume", mode="qualitative", direction="increase", unit="dB")
    )
    assert recovery.outcome == "applied"
    assert parameter.display_value == pytest.approx(-24)
    assert adapter.execute(command(adapter, "undo", target=False)).outcome == "applied"
    assert parameter.value == parameter.min


def test_pan_float32_rounding_does_not_hide_a_wrong_increment(engine):
    import struct

    adapter, song = engine

    class NativePan(Parameter):
        @Parameter.value.setter
        def value(self, value):
            Parameter.value.fset(self, struct.unpack("f", struct.pack("f", value))[0])

    song.tracks[0].mixer_device.panning = NativePan("pan_points", 0)
    positioned = adapter.execute(
        command(adapter, "pan", mode="absolute", amount=-30, unit="pan_points")
    )
    assert positioned.outcome == "applied"
    moved = adapter.execute(
        command(
            adapter,
            "pan",
            mode="qualitative",
            direction="increase",
            magnitude="large",
            unit="pan_points",
        )
    )
    assert moved.outcome == "applied"
    assert moved.changes[0].after == pytest.approx(20, abs=3e-6)
    assert abs(moved.changes[0].after - moved.changes[0].before - 50) < 3e-6


@pytest.mark.parametrize("declaration", ["yes", "unsure"])
def test_sync_declaration_blocks_song_changes_but_not_mixer(engine, declaration):
    adapter, song = engine
    adapter.declare_sync(adapter.session_id, declaration, "test-client")
    tempo = song.master_track.mixer_device.song_tempo
    original = tempo.value
    assert (
        adapter.execute(
            command(adapter, "tempo", target=False, mode="absolute", amount=125, unit="BPM")
        ).outcome
        == "rejected"
    )
    assert adapter.execute(command(adapter, "play", target=False)).outcome == "rejected"
    assert tempo.value == original
    assert song.is_playing is False
    assert adapter.execute(command(adapter, "mute", enabled=True)).outcome == "applied"
    assert song.tracks[0].mute is True


def test_no_sync_declaration_never_overrides_fresh_native_evidence(engine):
    adapter, song = engine
    snapshot = adapter.declare_sync(adapter.session_id, "no", "test-client")
    assert snapshot.tempo_governed is False
    assert snapshot.capabilities["native_tempo_governed"] is None
    song.is_ableton_link_enabled = True
    song.is_ableton_link_start_stop_sync_enabled = True
    assert adapter.execute(command(adapter, "play", target=False)).outcome == "rejected"
    assert song.is_playing is False
    assert (
        adapter.execute(
            command(adapter, "tempo", target=False, mode="absolute", amount=125, unit="BPM")
        ).outcome
        == "rejected"
    )
    assert song.master_track.mixer_device.song_tempo.value == 120
    song.is_ableton_link_enabled = False
    song.tempo_follower_enabled = True
    assert (
        adapter.execute(
            command(adapter, "tempo", target=False, mode="absolute", amount=125, unit="BPM")
        ).outcome
        == "rejected"
    )
    assert song.master_track.mixer_device.song_tempo.value == 120


@pytest.mark.parametrize("transition", ["owner", "document"])
def test_sync_declaration_cannot_survive_session_invalidation(engine, transition):
    adapter, _song = engine
    adapter.declare_sync(adapter.session_id, "no", "test-client")
    old_session = adapter.session_id
    if transition == "owner":
        snapshot = adapter.confirm_disposable(
            old_session, "I saved my work and this is a disposable Live set", "replacement"
        )
    else:
        adapter.application.song = Song()
        snapshot = adapter.snapshot()
    assert snapshot.session_id != old_session
    assert snapshot.capabilities["sync_declaration"] is None
    assert snapshot.transport_governed is None
    assert adapter.execute(command(adapter, "play", target=False)).outcome == "rejected"
    assert adapter.application.song.is_playing is False
    with pytest.raises(ValueError):
        adapter.declare_sync(old_session, "no", "test-client")


@pytest.mark.parametrize("declaration", [True, False, None, "", "NO", [], {}])
def test_invalid_sync_answer_cannot_replace_a_restrictive_declaration(engine, declaration):
    adapter, song = engine
    adapter.declare_sync(adapter.session_id, "yes", "test-client")
    with pytest.raises(ValueError):
        adapter.declare_sync(adapter.session_id, declaration, "test-client")
    assert adapter.snapshot().capabilities["sync_declaration"] == "yes"
    assert adapter.execute(command(adapter, "play", target=False)).outcome == "rejected"
    assert song.is_playing is False


def sync_terminal(adapter):
    bridge = SimpleNamespace(
        snapshot=adapter.snapshot,
        execute=lambda request: adapter.execute(request, client_id="test-client"),
        reconcile=adapter.reconcile,
        declare_sync=lambda session, answer: adapter.declare_sync(session, answer, "test-client"),
    )
    interpreter = SimpleNamespace(
        interpret=lambda text, snapshot, previous: Interpretation(
            "command",
            "",
            command(adapter, "tempo", target=False, mode="absolute", amount=125, unit="BPM"),
        )
    )
    return Terminal(bridge, interpreter)


def test_first_song_request_waits_for_declaration_then_reuses_it(engine):
    adapter, song = engine
    terminal = sync_terminal(adapter)
    tempo = song.master_track.mixer_device.song_tempo
    writes = tempo.writes
    assert terminal.submit("set tempo").outcome == "clarification"
    assert tempo.writes == writes
    assert terminal.submit("1").outcome == "applied"
    assert tempo.value == 125
    assert terminal.submit("set tempo again").outcome == "no_change"
    assert tempo.writes == writes + 1


@pytest.mark.parametrize("guard", ["automation", "recording", "link"])
def test_sync_answer_rechecks_guards_before_resuming_pending_command(engine, guard):
    adapter, song = engine
    terminal = sync_terminal(adapter)
    tempo = song.master_track.mixer_device.song_tempo
    writes = tempo.writes
    assert terminal.submit("set tempo").outcome == "clarification"
    if guard == "automation":
        tempo.automation_state = 1
    elif guard == "recording":
        song.record_mode = song.is_playing = True
    else:
        song.is_ableton_link_enabled = True
    assert terminal.submit("1").outcome == "rejected"
    assert tempo.value == 120
    assert tempo.writes == writes


def test_sync_update_blocks_tempo_undo_without_consuming_it(engine):
    adapter, song = engine
    terminal = sync_terminal(adapter)
    tempo = song.master_track.mixer_device.song_tempo
    original = tempo.value
    terminal.submit("set tempo")
    assert terminal.submit("1").outcome == "applied"
    assert terminal.submit("sync").outcome == "clarification"
    assert terminal.submit("2").outcome == "utility"
    assert terminal.submit("undo").outcome == "rejected"
    assert tempo.value == 125
    assert adapter.snapshot().capabilities["undo_available"] is True
    terminal.submit("sync")
    terminal.submit("1")
    assert terminal.submit("undo").outcome == "applied"
    assert tempo.value == original
    assert adapter.snapshot().capabilities["undo_available"] is False


def test_failed_sync_update_cannot_reuse_previous_no(engine):
    adapter, song = engine
    terminal = sync_terminal(adapter)
    terminal.submit("set tempo")
    assert terminal.submit("1").outcome == "applied"
    terminal.submit("sync")

    def disconnected(*args):
        raise ConnectionError("declaration not delivered")

    terminal.bridge.declare_sync = disconnected
    assert terminal.submit("2").outcome == "rejected"
    assert adapter.snapshot().capabilities["sync_declaration"] == "no"
    writes = song.master_track.mixer_device.song_tempo.writes
    assert terminal.submit("set tempo").outcome == "clarification"
    assert song.master_track.mixer_device.song_tempo.writes == writes


def test_sync_choice_cannot_authorize_a_reloaded_document(engine):
    adapter, song = engine
    terminal = sync_terminal(adapter)
    terminal.submit("set tempo")
    adapter.application.song = Song()
    assert terminal.submit("1").outcome == "rejected"
    assert adapter.application.song.master_track.mixer_device.song_tempo.value == 120
    assert song.master_track.mixer_device.song_tempo.value == 120
    assert adapter.snapshot().capabilities["sync_declaration"] is None


def test_new_request_cancels_sync_choice_without_authorizing_mutation(engine):
    adapter, song = engine
    terminal = sync_terminal(adapter)
    terminal.submit("set tempo")
    terminal.submit("status")
    assert terminal.submit("1").outcome == "rejected"
    assert song.master_track.mixer_device.song_tempo.value == 120
    assert terminal.submit("set tempo").outcome == "clarification"


def test_sync_question_accepts_named_answer_and_reasks_after_client_reconnect(engine):
    adapter, song = engine
    terminal = sync_terminal(adapter)
    terminal.submit("set tempo")
    assert terminal.submit("No").outcome == "applied"
    assert song.master_track.mixer_device.song_tempo.value == 125
    terminal.bridge.client_id = "reconnected-client"
    assert terminal.submit("set tempo").outcome == "clarification"
    assert song.master_track.mixer_device.song_tempo.value == 125


@pytest.mark.parametrize("playing,operation", [(False, "stop"), (True, "play")])
def test_restrictive_sync_declaration_still_allows_satisfied_transport(engine, playing, operation):
    adapter, song = engine
    song.is_playing = playing
    adapter.declare_sync(adapter.session_id, "yes", "test-client")
    terminal = sync_terminal(adapter)
    terminal.interpreter = SimpleNamespace(
        interpret=lambda text, snapshot, previous: Interpretation(
            "command", "", command(adapter, operation, target=False)
        )
    )
    assert terminal.submit(operation).outcome == "no_change"
    assert song.is_playing is playing
    assert song.current_song_time == 24


@pytest.mark.parametrize("playing", [False, True])
def test_restart_reaches_zero_when_continuation_restores_previous_position(engine, playing):
    adapter, song = engine
    adapter.declare_sync(adapter.session_id, "no", "test-client")
    song.is_playing = playing
    previous_position = song.current_song_time

    def resume_previous_position():
        # Reproduce the observed seek-then-continue outcome: the old stopped
        # position wins. This models the outcome, not Live's internal mechanism.
        song.current_song_time = previous_position
        song.is_playing = True

    song.continue_playing = resume_previous_position
    result = adapter.execute(command(adapter, "restart", target=False))
    assert result.outcome == "applied"
    assert result.snapshot.playing is True
    assert result.snapshot.song_time == 0
    assert result.undo_record is None


def test_already_playing_restart_does_not_acknowledge_an_unexpected_stop(engine):
    adapter, song = engine
    adapter.declare_sync(adapter.session_id, "no", "test-client")
    song.is_playing = True
    write = adapter._write

    def stop_during_seek(item):
        write(item)
        if item.control == "song_time":
            song.is_playing = False

    adapter._write = stop_during_seek
    result = adapter.execute(command(adapter, "restart", target=False))
    assert result.outcome == "unverified"
    assert result.snapshot.playing is False
    assert result.snapshot.capabilities["unresolved_request_id"] == result.request_id


def test_restart_elapsed_observation_uses_received_request_and_verified_seek(engine):
    adapter, song = engine
    adapter.declare_sync(adapter.session_id, "no", "test-client")
    pending = []
    song.continue_playing = lambda: pending.append(True)
    request = command(adapter, "restart", target=False)
    result = adapter.execute(request, observed_since=time.monotonic() - 1)
    assert result.outcome == "unverified"
    song.is_playing = pending.pop()
    song.current_song_time = 1.5  # Within the actual received-request interval at 120 BPM.
    settled = adapter.reconcile(request.request_id, resolve_partial=False)
    assert settled.outcome == "applied"
    assert settled.snapshot.playing is True


def test_restart_waits_for_deferred_seek_instead_of_requiring_immediate_zero(engine):
    adapter, song = engine
    adapter.declare_sync(adapter.session_id, "no", "test-client")
    song._position = song.current_song_time

    class DeferredSeekSong(type(song)):
        @property
        def current_song_time(self):
            return self._position

        @current_song_time.setter
        def current_song_time(self, value):
            if value == 0:
                self._pending_seek = True
            else:
                self._position = value

    song.__class__ = DeferredSeekSong
    pending = []
    song.continue_playing = lambda: pending.append(True)
    request = command(adapter, "restart", target=False)
    initial = adapter.execute(request, observed_since=time.monotonic() - 1)
    assert initial.outcome == "unverified"
    assert song.current_song_time == 24
    assert song._pending_seek
    song.is_playing = pending.pop()
    song._position = 1.5
    settled = adapter.reconcile(request.request_id, resolve_partial=False)
    assert settled.outcome == "applied"
    assert settled.snapshot.song_time == 1.5


def test_restart_cannot_pass_elapsed_bound_without_backward_transition(engine):
    adapter, song = engine
    adapter.declare_sync(adapter.session_id, "no", "test-client")
    song.current_song_time = 1.5

    class UnseekingSong(type(song)):
        @property
        def current_song_time(self):
            return self._position

        @current_song_time.setter
        def current_song_time(self, value):
            if value != 0:
                self._position = value

    song._position = 1.5
    song.__class__ = UnseekingSong
    result = adapter.execute(
        command(adapter, "restart", target=False), observed_since=time.monotonic() - 1
    )
    assert result.outcome == "unverified"
    assert result.snapshot.playing is True
    assert result.snapshot.song_time == 1.5


def test_early_transport_observation_cannot_clear_pending_mutation(engine):
    adapter, song = engine
    adapter.declare_sync(adapter.session_id, "no", "test-client")
    pending = []
    song.continue_playing = lambda: pending.append(True)
    request = command(adapter, "play", target=False)
    assert adapter.execute(request).outcome == "unverified"
    observed = adapter.reconcile(request.request_id, resolve_partial=False)
    assert observed.outcome == "unverified"
    assert observed.reconciled is False
    assert adapter.execute(command(adapter, "mute", enabled=True)).outcome == "rejected"
    assert song.tracks[0].mute is False
    song.is_playing = pending.pop()
    settled = adapter.reconcile(request.request_id, resolve_partial=False)
    assert settled.outcome == "applied"
    assert not pending


def test_unknown_automation_writing_blocks_mixer_but_not_stop(engine):
    adapter, song = engine
    adapter.declare_sync(adapter.session_id, "no", "test-client")
    song.session_automation_record = song.is_playing = True
    assert adapter.snapshot().recording is None
    assert adapter.execute(command(adapter, "mute", enabled=True)).outcome == "rejected"
    assert song.tracks[0].mute is False
    assert adapter.execute(command(adapter, "stop", target=False)).outcome == "applied"
    assert song.is_playing is False


def test_known_clip_recording_overrides_other_unknown_recording_flags(engine):
    adapter, song = engine
    song.is_playing = song.session_automation_record = True
    song.tracks[0].playing_slot_index = 0
    song.tracks[0].clip_slots = [
        SimpleNamespace(clip=SimpleNamespace(is_recording=False, is_overdubbing=True))
    ]
    assert adapter.snapshot().recording is True
    assert adapter.execute(command(adapter, "mute", enabled=True)).outcome == "rejected"
    assert song.tracks[0].mute is False
