"""Bounded native Live access. Called only from the control-surface scheduler.

No fader law, model calls, sockets, or global Live undo live in this module.
The read-only probe deliberately reports unsupported native observability.
"""

import math
import re
import sys
import time
import uuid
from dataclasses import dataclass, replace

from .contracts import (
    NEG_INF,
    SUPPORTED_LIVE,
    Change,
    Command,
    ControlState,
    ExecutionResult,
    LiveSnapshot,
    TargetRef,
    TrackState,
    supported_live,
)
from .semantics import make_undo_record, plan_command

MAX_TRACKS = 64
MAX_OBJECTS = 256
MAX_JOURNAL = 128


def _get(obj, name, default=None):
    try:
        return getattr(obj, name)
    except (AttributeError, ReferenceError, RuntimeError, TypeError, ValueError):
        return default


def _call(obj, name, default=None):
    try:
        return getattr(obj, name)()
    except (AttributeError, ReferenceError, RuntimeError, TypeError, ValueError):
        return default


def _finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _number(value):
    if _finite(value):
        return float(value)
    if isinstance(value, float) and value == -math.inf:
        return NEG_INF
    return None


def _boolean(value):
    return value if isinstance(value, bool) else None


def _same(left, right):
    try:
        return left is right or bool(left == right)
    except (ReferenceError, RuntimeError, TypeError, ValueError):
        return False


def _display(text, unit):
    """Parse native formatting, never turn raw normalized gain into dB."""
    if not isinstance(text, str):
        return None, 0.0
    text = text.strip().replace("−", "-")
    if unit == "dB" and re.fullmatch(r"-(?:inf|∞)(?:\s*dB)?", text, re.IGNORECASE):
        return NEG_INF, 0.0
    if unit == "pan_points":
        if text in ("C", "Center", "0"):
            return 0.0, 0.0
        match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([LR])", text)
        if not match:
            return None, 0.0
        digits, side = match.groups()
        return float(digits) * (-1 if side == "L" else 1), _precision(digits)
    suffix = r"\s*dB" if unit == "dB" else r"(?:\s*BPM)?"
    match = re.fullmatch(r"([+-]?\d+(?:\.\d+)?)" + suffix, text, re.IGNORECASE)
    if not match:
        return None, 0.0
    return float(match[1]), _precision(match[1])


def _precision(digits):
    decimals = len(digits.rsplit(".", 1)[1]) if "." in digits else 0
    return 0.5 * 10**-decimals


def _formatted(parameter, value):
    try:
        return parameter.str_for_value(value)
    except (AttributeError, ReferenceError, RuntimeError, TypeError, ValueError):
        return None


def _automation(parameter):
    state = _get(parameter, "automation_state")
    # These are Python DeviceParameter.AutomationState enum values, not Max APIs.
    return {0: "none", 1: "playing", 2: "overridden"}.get(state, "unknown")


def _parameter(parameter, unit, audio=True, mappings=None):
    raw = _number(_get(parameter, "value"))
    enabled = _boolean(_get(parameter, "is_enabled"))
    # ParameterState.enabled == 0; irrelevant/disabled controls are not usable.
    state = _get(parameter, "state")
    enabled = enabled and state == 0 if enabled is not None and state is not None else None
    control = ControlState(
        raw=raw, unit=unit, available=False, enabled=enabled, automation=_automation(parameter)
    )
    if audio is not True:
        control.reason = "Track has no observable usable audio output"
        return control
    if raw is None or parameter is None:
        control.reason = "Native parameter is unavailable"
        return control
    low = _get(parameter, "min")
    high = _get(parameter, "max")
    shown, precision = _display(_formatted(parameter, raw), unit)
    # Stock mixer mappings are stable for the same native parameter and bounds.
    # Current units/value, bounds, availability and automation are still read
    # every time; only endpoint formatting and nine-point calibration are reused.
    cached = mappings.get(unit) if mappings is not None else None
    validated = cached is not None and _same(parameter, cached[0]) and (low, high) == cached[1:3]
    if validated:
        minimum, maximum = cached[3:]
    else:
        minimum, _ = _display(_formatted(parameter, low), unit)
        maximum, _ = _display(_formatted(parameter, high), unit)
    numeric = _number(_get(parameter, "display_value"))
    if unit == "dB" and raw == low and shown == minimum == NEG_INF:
        # Suite 12.4.6: raw minimum formats as -inf while display_value is -70.
        # The native minimum plus its formatter, not that finite sentinel,
        # identifies silence. All finite levels still use numeric display_value.
        numeric = NEG_INF
    if unit == "pan_points":
        # Validate the native affine mapping at nine points against Live's own
        # formatter. Endpoints alone do not establish an ordinary-pan scale.
        if not (_finite(low) and _finite(high) and low < high and minimum == -50 and maximum == 50):
            control.reason = "Native ordinary-pan endpoints are not verified"
            return control
        if not validated:
            for index in range(9):
                fraction = index / 8
                point, tolerance = _display(
                    _formatted(parameter, low + (high - low) * fraction), unit
                )
                if not _finite(point) or abs(point - (-50 + 100 * fraction)) > tolerance:
                    control.reason = "Native ordinary-pan mapping is not verified"
                    return control
        numeric = -50 + 100 * (raw - low) / (high - low)
    if shown is None or numeric is None or minimum is None or maximum is None:
        control.reason = "Native numeric display value or displayed bounds unavailable"
        return control
    if numeric != shown and not (
        _finite(numeric) and _finite(shown) and abs(numeric - shown) <= precision
    ):
        control.reason = "Native numeric display does not agree with native units"
        return control
    control.value = numeric
    control.minimum = minimum
    control.maximum = maximum
    if unit == "dB" and minimum == NEG_INF:
        # Observed on Suite 12.4.6: display_value at native raw zero is -70,
        # but zero formats as -inf. Finite destinations must exceed this floor.
        control.finite_floor = -70.0
    # Suite 12.4.6 pan is float32: -0.6 reads -0.6000000238418579.
    # Half a float32 ULP at |raw|=1, mapped over the 100-point pan range,
    # is 2.9802322387695312e-6 points, far below displayed point precision.
    control.tolerance = 100 * 2**-25 if unit == "pan_points" else 1e-6
    control.available = True
    if mappings is not None:
        mappings[unit] = (parameter, low, high, minimum, maximum)
    return control


def _any_known(values):
    if any(value is True for value in values):
        return True
    return False if all(value is False for value in values) else None


@dataclass
class _Entry:
    command: Command
    before: LiveSnapshot
    plan: object
    result: object = None
    attempts: int = 0
    applied_writes: int = 0
    started: float = 0.0
    position_started: float = 0.0
    failure: str = ""


class LiveAdapter:
    """Production native adapter; application is Live.Application.get_application()."""

    def __init__(self, application, instance_id=None, surface_api=None):
        self.application = application
        self.surface_api = surface_api
        self.instance_id = instance_id or str(uuid.uuid4())
        self.session_id = str(uuid.uuid4())
        self.song = None
        self._objects = {}
        self._identities = {}
        self._parameter_maps = {}
        self._tempo_map = {}
        self._undo = None
        self._journal = {}
        self._unresolved = None
        self._client_id = None
        self._disposable_session = None
        self._sync_declaration = None
        self._document()

    def _invalidate(self):
        self.session_id = str(uuid.uuid4())
        self._objects.clear()
        self._identities.clear()
        self._parameter_maps.clear()
        self._tempo_map.clear()
        self._undo = None
        self._disposable_session = None
        self._sync_declaration = None
        if self._unresolved is None:
            self._journal.clear()
        # Unknown outcomes survive reconnect/document changes. They must be
        # reported explicitly; a new session must never turn them into retries.

    def _document(self):
        song = _call(self.application, "get_document")
        if not _same(song, self.song):
            self.song = song
            self._invalidate()
        return song

    def confirm_disposable(self, session_id, confirmation, client_id):
        self._document()
        if not isinstance(client_id, str) or not client_id or len(client_id) > 128:
            raise ValueError("Invalid client identity")
        if (
            session_id != self.session_id
            or confirmation != "I saved my work and this is a disposable Live set"
        ):
            raise ValueError(
                "Confirm the current disposable set using the exact confirmation phrase"
            )
        if self._unresolved is not None:
            raise ValueError("Reconcile the outstanding request before claiming mutation ownership")
        if client_id != self._client_id:
            self._invalidate()
            self._client_id = client_id
        self._disposable_session = self.session_id
        return self.snapshot()

    def declare_sync(self, session_id, declaration, client_id):
        self._document()
        if (
            session_id != self.session_id
            or self._disposable_session != self.session_id
            or not client_id
            or client_id != self._client_id
        ):
            raise ValueError("Only the confirmed owner may declare sync for the current session")
        if self._unresolved is not None:
            raise ValueError("Reconcile the outstanding request before changing sync declaration")
        if type(declaration) is not str or declaration not in ("no", "yes", "unsure"):
            raise ValueError("Choose no, yes, or unsure for external synchronization")
        self._sync_declaration = declaration
        return self.snapshot()

    def _identity(self, obj, previous):
        try:
            track_id = previous.get(obj)
        except (ReferenceError, RuntimeError):
            # A deleted native handle can invalidate equality during a collision.
            # It must not identify a replacement as the previously deleted track.
            track_id = None
        if track_id is None:
            track_id = str(uuid.uuid4())
        self._objects[track_id] = obj
        self._identities[obj] = track_id
        return TargetRef(self.session_id, track_id)

    def _track(self, obj, kind, previous):
        ref = self._identity(obj, previous)
        if kind is None:
            if _get(obj, "is_foldable") is True:
                kind = "group"
            elif _get(obj, "has_midi_input") is True:
                kind = "midi"
            elif _get(obj, "has_audio_input") is True:
                kind = "audio"
            else:
                kind = "unknown"
        mixer = _get(obj, "mixer_device")
        mode = {0: "stereo", 1: "split"}.get(_get(mixer, "panning_mode"))
        mappings = self._parameter_maps.setdefault(ref.track_id, {})
        audio = _get(obj, "has_audio_output")
        controls = {
            "volume": _parameter(_get(mixer, "volume"), "dB", audio, mappings),
            "pan": _parameter(_get(mixer, "panning"), "pan_points", audio, mappings),
        }
        activator = _get(mixer, "track_activator")
        for name in ("mute", "solo"):
            value = _boolean(_get(obj, name))
            enabled = value is not None
            if name == "mute":
                enabled = (
                    enabled
                    and _get(activator, "is_enabled") is True
                    and _get(activator, "state") == 0
                )
            controls[name] = ControlState(
                raw=value,
                value=value,
                unit="bool",
                available=True if value is not None else (False if kind == "master" else None),
                enabled=enabled,
                automation=_automation(activator) if name == "mute" else "nonautomatable",
            )
        controls["pan_mode"] = ControlState(raw=mode, value=mode, available=mode is not None)
        for name, native in (
            ("pan_left", "left_split_stereo"),
            ("pan_right", "right_split_stereo"),
        ):
            raw = _number(_get(_get(mixer, native), "value"))
            controls[name] = ControlState(raw=raw, value=raw, available=raw is not None)
        hierarchy = []
        parent = _get(obj, "group_track")
        seen = []
        while (
            parent is not None
            and len(seen) < MAX_OBJECTS
            and not any(_same(parent, old) for old in seen)
        ):
            seen.append(parent)
            hierarchy.insert(0, str(_get(parent, "name", "Unknown group")))
            parent = _get(parent, "group_track")
        return TrackState(
            ref,
            str(_get(obj, "name", "Unknown track")),
            kind,
            hierarchy,
            controls,
            mode,
            kind in ("audio", "midi"),
        )

    def _recording(self, tracks, playing):
        song = self.song
        names = ("record_mode", "session_record", "session_automation_record", "is_counting_in")
        flags = [_boolean(_get(song, key)) for key in names]
        status = _get(song, "session_record_status")
        if flags[3] is True or status in (1, 2):
            return True, "Count-in or Session recording is active"
        if playing is True and (flags[0] is True or flags[1] is True):
            return True, "Arrangement or Session recording is active"
        unknown = [name + " is unavailable" for name, value in zip(names, flags) if value is None]
        if status not in (0, 1, 2):
            unknown.append("session_record_status is unavailable")
        if playing is None:
            unknown.append("Playback state is unavailable")
        # Enabled is not proof of an active automation-writing gesture.
        if playing is True and flags[2] is True:
            unknown.append("Automation recording is enabled; active writing is unobservable")
        for track in tracks:
            for index_name in ("playing_slot_index", "fired_slot_index"):
                index = _get(track, index_name)
                if not isinstance(index, int):
                    unknown.append(index_name + " is unavailable")
                    continue
                if index < 0:
                    continue
                try:
                    clip = track.clip_slots[index].clip
                    for name in ("is_recording", "is_overdubbing"):
                        value = _boolean(_get(clip, name))
                        if value is True:
                            return True, "Clip recording or overdubbing is active"
                        if value is None:
                            unknown.append("Active/triggered clip " + name + " is unavailable")
                except (AttributeError, ReferenceError, RuntimeError, TypeError, ValueError):
                    unknown.append("Active/triggered clip cannot be inspected")
        return (None, "; ".join(dict.fromkeys(unknown))) if unknown else (False, "")

    def snapshot(self):
        song = self._document()
        version = _call(self.application, "get_version_string", "unknown")
        variant = _call(self.application, "get_variant", "unknown")
        reasons = []
        if not supported_live(version):
            reasons.append(
                "Only stable Live Suite "
                + SUPPORTED_LIVE
                + " is supported; connected "
                + str(version)
            )
        if variant != "Suite":
            reasons.append("Connected edition is not verified Suite: " + str(variant))
        if song is None:
            reasons.append("No Live document is available")
        native_tracks = list(_get(song, "tracks", ()))
        returns = list(_get(song, "return_tracks", ()))
        master = _get(song, "master_track")
        all_objects = [(obj, None) for obj in native_tracks] + [(obj, "return") for obj in returns]
        if master is not None:
            all_objects.append((master, "master"))
        supported_count = sum(_get(obj, "is_foldable") is False for obj in native_tracks)
        if supported_count > MAX_TRACKS or len(all_objects) > MAX_OBJECTS:
            reasons.append("Set exceeds bounded 64-track/256-observed-object workload")
            all_objects = all_objects[:MAX_OBJECTS]
        previous = self._identities
        self._identities = {}
        self._objects = {}
        tracks = [self._track(obj, kind, previous) for obj, kind in all_objects]
        self._parameter_maps = {
            track_id: mappings
            for track_id, mappings in self._parameter_maps.items()
            if track_id in self._objects
        }
        playing = _boolean(_get(song, "is_playing"))
        link = _boolean(_get(song, "is_ableton_link_enabled"))
        link_sync = _boolean(_get(song, "is_ableton_link_start_stop_sync_enabled"))
        follower = _boolean(_get(song, "tempo_follower_enabled"))
        # The declaration supplies otherwise-unknown synchronization state,
        # not native evidence. Fresh native positive evidence always wins.
        native_tempo_governed = _any_known([link, follower, None])
        native_transport_governed = _any_known(
            [link and link_sync if link is not None and link_sync is not None else None, None]
        )
        declared = {"no": False, "yes": True, "unsure": None}.get(self._sync_declaration)
        tempo_governed = True if native_tempo_governed is True else declared
        transport_governed = True if native_transport_governed is True else declared
        tempo = _parameter(
            _get(_get(master, "mixer_device"), "song_tempo"), "BPM", mappings=self._tempo_map
        )
        if self._disposable_session != self.session_id:
            reasons.append("Manual saved-work/disposable-set confirmation is required")
        song_time = _number(_get(song, "current_song_time"))
        recording, recording_reason = self._recording(native_tracks[:MAX_OBJECTS], playing)
        capabilities = {
            "play": callable(_get(song, "continue_playing")),
            "stop": callable(_get(song, "stop_playing")),
            "restart": callable(_get(song, "continue_playing"))
            and _finite(_get(song, "current_song_time")),
            "variant": variant,
            "build_id": _call(self.application, "get_build_id", "unknown"),
            "native_sync_observable": False,
            "native_sync_reason": "Python MIDI external clock/start-stop observability is not established",
            "link_enabled": link,
            "link_start_stop_enabled": link_sync,
            "tempo_follower_enabled": follower,
            "sync_declaration": self._sync_declaration,
            "native_tempo_governed": native_tempo_governed,
            "native_transport_governed": native_transport_governed,
            "recording_reason": recording_reason,
            "disposable_confirmed": self._disposable_session == self.session_id,
            "unresolved_request_id": self._unresolved,
            "undo_available": self._undo is not None,
            "undo_requires_sync": bool(
                self._undo and any(value.control == "tempo" for value in self._undo.values)
            ),
        }
        return LiveSnapshot(
            self.instance_id,
            self.session_id,
            str(version),
            sys.version.split()[0],
            not reasons,
            reasons,
            tracks,
            tempo,
            playing,
            song_time,
            recording,
            tempo_governed,
            transport_governed,
            capabilities,
        )

    def probe(self):
        """Read-only exact-runtime evidence through the same production adapter."""
        snapshot = self.snapshot()
        parameters = []
        for track in snapshot.tracks:
            obj = self._objects[track.ref.track_id]
            mixer = _get(obj, "mixer_device")
            for name, native in (
                ("volume", "volume"),
                ("pan", "panning"),
                ("mute", "track_activator"),
            ):
                parameter = _get(mixer, native)
                low, high = _get(parameter, "min"), _get(parameter, "max")
                parameters.append(
                    {
                        "target": track.ref,
                        "control": name,
                        "raw": _number(_get(parameter, "value")),
                        "numeric_display": _number(_get(parameter, "display_value")),
                        "raw_min": _number(low),
                        "raw_max": _number(high),
                        "formatted": _formatted(parameter, _get(parameter, "value")),
                        "formatted_min": _formatted(parameter, low),
                        "formatted_max": _formatted(parameter, high),
                        "automation": _automation(parameter),
                        "enabled": _boolean(_get(parameter, "is_enabled")),
                        "parameter_state": _get(parameter, "state"),
                        "display_value_doc": str(
                            _get(_get(type(parameter), "display_value"), "__doc__", "")
                        )[:1000],
                    }
                )
        native_names = [
            name
            for name in dir(self.song)
            if any(word in name.lower() for word in ("sync", "external", "follow", "record"))
        ]
        return {
            "snapshot": snapshot,
            "parameters": parameters,
            "song_observability_names": native_names,
            "application_observability_names": [
                name
                for name in dir(self.application)
                if any(
                    word in name.lower()
                    for word in ("sync", "midi", "tempo", "record", "preference")
                )
            ],
            "surface_observability_names": [
                name
                for name in dir(self.surface_api)
                if any(
                    word in name.lower()
                    for word in ("sync", "midi", "tempo", "record", "preference")
                )
            ],
            "continue_playing_doc": str(_get(_get(self.song, "continue_playing"), "__doc__", ""))[
                :1000
            ],
            "validation": "Read-only observations, not certification of setters, transport transitions, or release acceptance",
        }

    @staticmethod
    def _control(snapshot, target, name):
        if target is None:
            if name == "tempo":
                return snapshot.tempo
            return ControlState(
                raw=getattr(snapshot, name), value=getattr(snapshot, name), available=True
            )
        for track in snapshot.tracks:
            if track.ref == target:
                return track.controls.get(name, ControlState())
        return ControlState()

    def _preflight_native(self, plan):
        """Validate every raw undo bound before a multi-control write starts."""
        for write in plan.writes:
            if not write.raw or write.control in ("mute", "solo"):
                continue
            if write.target is None and write.control == "tempo":
                parameter = self.song.master_track.mixer_device.song_tempo
            elif write.target is not None and write.control in ("volume", "pan"):
                obj = self._objects.get(write.target.track_id)
                if obj is None or write.target.session_id != self.session_id:
                    raise ValueError("Undo target was deleted or replaced")
                parameter = getattr(
                    obj.mixer_device, "volume" if write.control == "volume" else "panning"
                )
            else:
                raise ValueError("Unsupported raw write")
            if not (
                _finite(write.value)
                and _finite(parameter.min)
                and _finite(parameter.max)
                and parameter.min <= write.value <= parameter.max
            ):
                raise ValueError("Recorded raw undo value is outside the current native bounds")

    def _write(self, write):
        if write.target is None:
            if write.control == "playing":
                method = "continue_playing" if write.value else "stop_playing"
                getattr(self.song, method)()
                return
            if write.control == "song_time":
                self.song.current_song_time = write.value
                return
            if write.control != "tempo":
                raise ValueError("Unsupported song control")
            parameter = self.song.master_track.mixer_device.song_tempo
        else:
            if write.target.session_id != self.session_id:
                raise ValueError("Stale target session")
            obj = self._objects.get(write.target.track_id)
            if obj is None:
                raise ValueError("Track was deleted or replaced")
            if write.control in ("mute", "solo"):
                setattr(obj, write.control, write.value)
                return
            native = {"volume": "volume", "pan": "panning"}.get(write.control)
            if native is None:
                raise ValueError("Unsupported mixer control")
            parameter = getattr(obj.mixer_device, native)
        if write.raw:
            parameter.value = write.value
        elif write.value == NEG_INF:
            if _display(parameter.str_for_value(parameter.min), "dB")[0] != NEG_INF:
                raise ValueError("Native infinity endpoint no longer matches preflight")
            parameter.value = parameter.min
        elif write.control == "pan":
            parameter.value = (
                parameter.min + (parameter.max - parameter.min) * (write.value + 50) / 100
            )
        else:
            parameter.display_value = write.value

    def _changes(self, entry, after):
        changes = []
        seen = set()
        for item in list(entry.plan.writes) + list(entry.plan.preserve):
            key = (item.target, item.control)
            if key in seen:
                continue
            seen.add(key)
            before_control = self._control(entry.before, item.target, item.control)
            after_control = self._control(after, item.target, item.control)
            if before_control.raw != after_control.raw:
                changes.append(
                    Change(
                        item.target,
                        item.control,
                        before_control.value,
                        after_control.value,
                        before_control.unit,
                        before_control.raw,
                        after_control.raw,
                    )
                )
        return changes

    def _verified(self, entry, after):
        if after.session_id != entry.before.session_id:
            return False, "Live session changed before readback"
        for write in entry.plan.writes:
            control = self._control(after, write.target, write.control)
            actual = control.raw if write.raw else control.value
            expected = write.value
            if write.control == "song_time" and after.playing is True:
                # Live publishes a zero-seek asynchronously: the immediate
                # property read can still return the previous position.
                # Bound elapsed from receipt of this authenticated request, not
                # from the later native preflight: Live's deferred transport
                # publication can advance the playhead before readback.
                elapsed = max(0.0, time.monotonic() - entry.position_started)
                bpm = after.tempo.value
                limit = expected + elapsed * bpm / 60 + 1e-6 if _finite(bpm) else None
                if not (_finite(actual) and _finite(bpm) and expected <= actual <= limit):
                    if entry.command.operation == "restart" and _finite(actual):
                        detail = (
                            f"observed {actual:.6f} beats, limit {limit:.6f} beats "
                            f"after {elapsed:.6f}s since request receipt "
                            f"({max(0.0, time.monotonic() - entry.started):.6f}s in native execute)"
                        )
                        return False, "Song-position transition was not verified; " + detail
                    return False, "Song-position transition was not verified"
                if (
                    entry.command.operation == "restart"
                    and entry.before.song_time > 0
                    and actual >= entry.before.song_time
                ):
                    return False, "Song-position restart was not independently observed"
            elif actual != expected and not (
                _finite(actual)
                and _finite(expected)
                and abs(actual - expected) <= control.tolerance
            ):
                return False, "Readback differs for " + write.control
        for preserve in entry.plan.preserve:
            actual = self._control(after, preserve.target, preserve.control).raw
            if actual is None or actual != preserve.raw:
                return False, "Preservation failed for " + preserve.control
        if entry.command.operation in ("play", "stop"):
            old, new, bpm = entry.before.song_time, after.song_time, after.tempo.value
            elapsed = max(0.0, time.monotonic() - entry.started)
            if not (
                _finite(old)
                and _finite(new)
                and _finite(bpm)
                and old <= new <= old + elapsed * bpm / 60 + 1e-6
            ):
                return False, "Current-position continuation/preservation was not verified"
        return True, ""

    def _finish(self, entry, after):
        verified, reason = self._verified(entry, after)
        changes = self._changes(entry, after)
        if verified and entry.applied_writes == len(entry.plan.writes):
            if entry.command.operation == "undo":
                self._undo = None
            elif entry.plan.undo_eligible and changes:
                self._undo = make_undo_record(entry.command, entry.before, after, entry.plan)
            result = ExecutionResult(
                entry.command.request_id,
                entry.before.session_id,
                "applied" if changes else "no_change",
                entry.plan.reason or "Applied and verified",
                entry.command.operation,
                entry.command.target,
                changes=changes,
                undo_record=self._undo,
                snapshot=after,
            )
            self._unresolved = None
        else:
            self._unresolved = entry.command.request_id
            result = ExecutionResult(
                entry.command.request_id,
                entry.before.session_id,
                "unverified",
                entry.failure or reason or "Native mutation outcome is unresolved",
                entry.command.operation,
                entry.command.target,
                partial_effects=changes,
                snapshot=after,
            )
        after.capabilities["unresolved_request_id"] = self._unresolved
        after.capabilities["undo_available"] = self._undo is not None
        after.capabilities["undo_requires_sync"] = bool(
            self._undo and any(value.control == "tempo" for value in self._undo.values)
        )
        result.remaining_solos = [
            track.name
            for track in after.tracks
            if not track.eligible and track.controls.get("solo", ControlState()).value is True
        ]
        entry.result = result
        return result

    def execute(self, command, client_id=None, *, observed_since=None):
        if not isinstance(command, Command):
            raise TypeError("Only a typed Command may execute")
        started = time.monotonic()
        prior = self._journal.get(command.request_id)
        if prior is not None:
            if prior.command != command:
                raise ValueError("Request ID is already bound to a different command")
            return prior.result or self.reconcile(command.request_id)
        before = self.snapshot()
        if client_id is not None and client_id != self._client_id:
            return ExecutionResult(
                command.request_id,
                before.session_id,
                "rejected",
                "This client has not confirmed ownership of the current disposable session",
                command.operation,
                command.target,
                snapshot=before,
            )
        if self._unresolved is not None:
            return ExecutionResult(
                command.request_id,
                before.session_id,
                "rejected",
                "Reconcile request " + self._unresolved + " before further mutations",
                command.operation,
                command.target,
                snapshot=before,
            )
        if len(self._journal) >= MAX_JOURNAL:
            return ExecutionResult(
                command.request_id,
                before.session_id,
                "rejected",
                "Request journal is full; reconnect after reconciling all outcomes",
                command.operation,
                command.target,
                snapshot=before,
            )
        plan = plan_command(command, before, self._undo)
        entry = _Entry(
            command,
            before,
            plan,
            started=started,
            position_started=(
                observed_since
                if observed_since is not None and observed_since <= started
                else started
            ),
        )
        self._journal[command.request_id] = entry
        if plan.rejected or not plan.writes:
            entry.result = ExecutionResult(
                command.request_id,
                before.session_id,
                "rejected" if plan.rejected else "no_change",
                plan.reason,
                command.operation,
                command.target,
                undo_record=self._undo,
                snapshot=before,
                needs_absolute=plan.needs_absolute,
            )
            return entry.result
        try:
            self._preflight_native(plan)
        except (
            AttributeError,
            ReferenceError,
            RuntimeError,
            TypeError,
            ValueError,
            OSError,
            ArithmeticError,
        ):
            entry.result = ExecutionResult(
                command.request_id,
                before.session_id,
                "rejected",
                "Native raw-value preflight failed; no mutation",
                command.operation,
                command.target,
                snapshot=before,
            )
            return entry.result
        if self._disposable_session != before.session_id:
            entry.result = ExecutionResult(
                command.request_id,
                before.session_id,
                "rejected",
                "Confirm the current disposable set before mutation",
                command.operation,
                command.target,
                snapshot=before,
            )
            return entry.result
        self._unresolved = command.request_id
        try:
            for write in plan.writes:
                entry.attempts += 1
                self._write(write)
                entry.applied_writes += 1
            after = self.snapshot()
            return self._finish(entry, after)
        except (
            AttributeError,
            ReferenceError,
            RuntimeError,
            TypeError,
            ValueError,
            OSError,
            ArithmeticError,
        ) as error:
            entry.failure = (
                "Native mutation/readback failed ("
                + type(error).__name__
                + "); no replay or unverified rollback"
            )
            try:
                return self._finish(entry, self.snapshot())
            except (
                AttributeError,
                ReferenceError,
                RuntimeError,
                TypeError,
                ValueError,
                OSError,
                ArithmeticError,
            ):
                entry.result = ExecutionResult(
                    command.request_id,
                    before.session_id,
                    "unverified",
                    entry.failure,
                    command.operation,
                    command.target,
                )
                return entry.result

    def cancel_unstarted(self, command):
        if not isinstance(command, Command):
            raise TypeError("Only typed commands can be cancelled")
        existing = self._journal.get(command.request_id)
        if existing is not None:
            return existing.result or self.reconcile(command.request_id)
        before = self.snapshot()
        plan = plan_command(command, before, self._undo)
        result = ExecutionResult(
            command.request_id,
            before.session_id,
            "rejected",
            "Scheduling deadline elapsed before execution; no mutation",
            command.operation,
            command.target,
            snapshot=before,
        )
        self._journal[command.request_id] = _Entry(command, before, plan, result=result)
        return result

    def reconcile(self, request_id, *, resolve_partial=True):
        entry = self._journal.get(request_id)
        if entry is None:
            snapshot = self.snapshot()
            return ExecutionResult(
                request_id,
                snapshot.session_id,
                "unverified",
                "Request is absent from this instance's journal; it will not be replayed",
                snapshot=snapshot,
            )
        if entry.result is not None and (
            entry.result.outcome != "unverified" or entry.result.reconciled
        ):
            return replace(
                entry.result, snapshot=self.snapshot(), undo_record=self._undo, reconciled=True
            )
        after = self.snapshot()
        result = self._finish(entry, after)
        if (
            resolve_partial
            and result.outcome == "unverified"
            and after.session_id == entry.before.session_id
        ):
            # A completed scheduler call plus fresh complete affected-state
            # observation reconciles a known partial failure, not success.
            affected = list(entry.plan.writes) + list(entry.plan.preserve)
            if all(
                self._control(after, item.target, item.control).raw is not None for item in affected
            ):
                self._unresolved = None
                result.reason += (
                    "; current partial state reconciled, no replay; previous undo slot preserved"
                )
                after.capabilities["unresolved_request_id"] = None
        result.reconciled = self._unresolved is None
        return result
