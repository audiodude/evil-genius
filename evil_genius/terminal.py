"""Serial terminal orchestration; no Live mutation outside the typed bridge."""

from __future__ import annotations

import argparse
import json
import math
import time
from dataclasses import dataclass, replace
from uuid import uuid4

from .contracts import (
    SUPPORTED_LIVE,
    Command,
    ExecutionResult,
    Interpretation,
    LiveSnapshot,
    TargetRef,
)


@dataclass
class Turn:
    outcome: str
    text: str
    result: ExecutionResult | None = None
    interpretation: Interpretation | None = None
    elapsed: float = 0.0
    interpretation_seconds: float = 0.0
    bridge_seconds: float = 0.0


@dataclass
class Pending:
    instance_id: str
    session_id: str
    interpretation: Interpretation


@dataclass
class PendingSync:
    instance_id: str
    session_id: str
    command: Command | None = None


def show_value(value, unit=""):
    if value is None:
        return "unobserved"
    if value == "-inf":
        return "−∞ dB"
    if unit == "pan_points":
        return "center" if value == 0 else f"{abs(value):g}{'L' if value < 0 else 'R'}"
    if isinstance(value, bool):
        return "on" if value else "off"
    if isinstance(value, (float, int)):
        return f"{value:g}{' ' + unit if unit else ''}"
    return str(value)


def target_label(ref, snapshot):
    if ref is None:
        return "song"
    if snapshot is not None:
        for track in snapshot.tracks:
            if track.ref == ref:
                return " / ".join(track.hierarchy + [track.name]) + f" [{ref.track_id}]"
    return f"track [{ref.track_id}]"


def format_result(result, snapshot):
    lines = [
        (
            f"{result.outcome}: {result.operation or 'command'} — "
            f"{target_label(result.target, snapshot)}: {result.reason}"
        )
    ]
    for change in result.changes:
        lines.append(
            f"  {target_label(change.target, snapshot)} {change.control}: "
            f"{show_value(change.before, change.unit)} → "
            f"{show_value(change.after, change.unit)}"
        )
    for change in result.partial_effects:
        lines.append(
            f"  Known partial effect: {target_label(change.target, snapshot)} "
            f"{change.control}: {show_value(change.before, change.unit)} → "
            f"{show_value(change.after, change.unit)}"
        )
    if result.remaining_solos:
        lines.append("  Remaining solos: " + ", ".join(result.remaining_solos))
    if result.target and snapshot:
        track = next((t for t in snapshot.tracks if t.ref == result.target), None)
        if track:
            mute = track.controls.get("mute")
            if mute and mute.value is True:
                lines.append("  Target remains muted.")
    if result.needs_absolute:
        lines.append(
            "Clarification required: give an absolute dB level (for example, set it to -24 dB)."
        )
    return "\n".join(lines)


def help_text():
    from .semantics import ACTION_REGISTRY, PRESETS

    return "\n".join(
        [
            "Actions: " + ", ".join(ACTION_REGISTRY),
            "Utilities: help, tracks, status, sync, reconcile, undo, quit. Number selects a pending choice.",
            "Volume: absolute/relative dB. Tempo: absolute/relative BPM. Pan: -50=50L, 0=center, +50=50R.",
            "Qualitative presets (slight/default/large): " + json.dumps(PRESETS, sort_keys=True),
            "Qualitative volume-up on a muted track only unmutes; volume-down leaves it muted.",
            "Explicit dB edits preserve mute. Unmuted -∞ qualitative up starts at -24 dB; explicit relative up needs an absolute level.",
            "Solo requires additive or exclusive mode. Exclusive clears only supported audio/MIDI solos.",
            "Play resumes current position; stop does not rewind; restart plays from song beginning.",
            "Undo restores raw prior values of the last actual mixer/tempo change, deliberately overwriting intervening manual edits.",
            "Transport, no-ops, failures, and utilities preserve undo. Successful undo consumes it.",
            "Automation, recording, external synchronization, unknown capabilities, and stale identities can block edits.",
            "First tempo/transport request asks about Link, Tempo Follower, and MIDI sync receiving AND sending.",
            "Only an explicit No permits otherwise-safe tempo/transport changes; native unsafe evidence still blocks them.",
            "Use sync before changing synchronization settings. Declarations reset on reconnect/restart/set change.",
            "No bounds clamping, split-pan editing, groups/returns/master mixer editing, recording, clips/devices, compound requests, or GUI fallback.",
            "Readback verifies controls, not audibility or protection from external writers.",
        ]
    )


class Terminal:
    def __init__(self, bridge, interpreter):
        self.bridge = bridge
        self.interpreter = interpreter
        self.snapshot: LiveSnapshot | None = None
        self.previous_target: TargetRef | None = None
        self.pending: Pending | PendingSync | None = None
        self.unresolved: str | None = None
        self._busy = False
        self._sync_reconfirm = False
        self._bridge_client_id = getattr(bridge, "client_id", None)

    def _observe(self, snapshot):
        if self.snapshot and (snapshot.instance_id, snapshot.session_id) != (
            self.snapshot.instance_id,
            self.snapshot.session_id,
        ):
            self.previous_target = None
            self.pending = None
            self._sync_reconfirm = False
        self.snapshot = snapshot
        if self.previous_target and not any(
            t.ref == self.previous_target and t.eligible for t in snapshot.tracks
        ):
            self.previous_target = None

    def _refresh(self):
        self._observe(self.bridge.snapshot())
        client_id = getattr(self.bridge, "client_id", None)
        if client_id != self._bridge_client_id:
            self._bridge_client_id = client_id
            self.previous_target = None
            self.pending = None
            self._sync_reconfirm = True
        return self.snapshot

    def _accept_result(self, result, command=None):
        if result.snapshot:
            self._observe(result.snapshot)
        if result.outcome == "unverified" and not result.reconciled:
            self.unresolved = result.request_id
        elif self.unresolved == result.request_id:
            self.unresolved = None
        if (
            result.outcome in ("applied", "no_change")
            and result.target
            and self.snapshot
            and result.session_id == self.snapshot.session_id
            and any(t.ref == result.target and t.eligible for t in self.snapshot.tracks)
        ):
            self.previous_target = result.target
        return Turn(
            "clarification" if result.needs_absolute else result.outcome,
            format_result(result, self.snapshot),
            result=result,
        )

    def _reconcile(self):
        if not self.unresolved:
            return Turn("no_change", "No unresolved execution.")
        result = self.bridge.reconcile(self.unresolved)
        return self._accept_result(result)

    def _prompt_sync(self, command=None):
        self.pending = PendingSync(self.snapshot.instance_id, self.snapshot.session_id, command)
        self._sync_reconfirm = True
        return Turn(
            "clarification",
            "Are you using external synchronization? Include Ableton Link, Tempo Follower, "
            "and MIDI clock/start-stop receiving AND sending.\n"
            "  1. No — none of these are in use\n"
            "  2. Yes\n"
            "  3. Not sure\n"
            "Only No permits otherwise-safe tempo/transport changes. Native unsafe evidence "
            "still overrides No. Use sync before changing these settings; reconnect/restart/"
            "set change clears this declaration.",
        )

    def _answer_sync(self, pending, index):
        if index not in (0, 1, 2):
            return Turn("clarification", "Choose 1 (No), 2 (Yes), or 3 (Not sure).")
        declaration = ("no", "yes", "unsure")[index]
        # Until acknowledged, never reuse a previous No after an attempted update.
        self._sync_reconfirm = True
        snapshot = self.bridge.declare_sync(pending.session_id, declaration)
        if (snapshot.instance_id, snapshot.session_id) != (
            pending.instance_id,
            pending.session_id,
        ) or snapshot.capabilities.get("sync_declaration") != declaration:
            raise RuntimeError("Synchronization declaration was not acknowledged")
        self._observe(snapshot)
        self.pending = None
        self._sync_reconfirm = False
        if pending.command:
            return self._execute(pending.command)
        return Turn(
            "utility",
            f"External synchronization declaration: {declaration}. "
            "Use sync before changing settings; native guards remain active.",
        )

    def _confirm_restart_from_readback(self, command, result, started, before):
        """Certify a reconciled native timing refusal using the client's earlier clock."""
        after = result.snapshot
        if (
            result.outcome != "unverified"
            or not result.reconciled
            or not result.reason.startswith("Song-position transition was not verified")
            or result.request_id != command.request_id
            or result.session_id != command.session_id
            or after is None
            or (after.instance_id, after.session_id) != (before.instance_id, command.session_id)
            or after.capabilities.get("unresolved_request_id") is not None
            or after.playing is not True
            or after.recording is not False
            or after.tempo.value != before.tempo.value
        ):
            return result
        bpm, position = after.tempo.value, after.song_time
        effects = result.partial_effects
        seeks = [
            change for change in effects if change.target is None and change.control == "song_time"
        ]
        if (
            len(seeks) != 1
            or any(
                change.target is not None or change.control not in ("song_time", "playing")
                for change in effects
            )
            or any(change.control == "playing" and change.after is not True for change in effects)
            or not all(
                type(value) in (int, float) and math.isfinite(value)
                for value in (bpm, position, seeks[0].before, seeks[0].after)
            )
            or bpm <= 0
            or not (0 <= position == seeks[0].after < seeks[0].before)
            or position > (time.perf_counter() - started) * bpm / 60 + 1e-6
        ):
            return result
        return replace(
            result,
            outcome="applied",
            reason="Restart verified by terminal-clock native readback; native timing acknowledgement was unverified",
            changes=effects,
            partial_effects=[],
        )

    def _execute(self, command):
        if self.unresolved:
            return Turn(
                "unverified",
                f"Mutations blocked by unresolved request {self.unresolved}; use reconcile or status.",
            )
        if not self.snapshot or command.session_id != self.snapshot.session_id:
            return Turn("rejected", "Session changed; request the operation again.")
        if command.target and not any(
            t.ref == command.target and t.eligible for t in self.snapshot.tracks
        ):
            return Turn("rejected", "Target was deleted or replaced; request the operation again.")
        requires_sync = command.operation in ("tempo", "play", "stop", "restart") or (
            command.operation == "undo"
            and self.snapshot.capabilities.get("undo_requires_sync") is True
        )
        if requires_sync:
            declaration = self.snapshot.capabilities.get("sync_declaration")
            if self._sync_reconfirm or declaration not in ("no", "yes", "unsure"):
                return self._prompt_sync(command)
        before = self.snapshot
        started = time.perf_counter()
        self.unresolved = command.request_id  # Install before dispatch, including interrupt paths.
        try:
            result = self.bridge.execute(command)
        except (RuntimeError, OSError, ValueError, TypeError, LookupError) as exc:
            try:
                result = self.bridge.reconcile(command.request_id)
            except (RuntimeError, OSError, ValueError, TypeError, LookupError):
                return Turn(
                    "unverified",
                    "Execution acknowledgement unavailable; no replay. "
                    f"Request {command.request_id} blocks mutations. {type(exc).__name__}",
                    bridge_seconds=time.perf_counter() - started,
                )
        if result.request_id != command.request_id or result.session_id != command.session_id:
            return Turn(
                "unverified",
                "Mismatched execution acknowledgement; mutations remain blocked.",
                bridge_seconds=time.perf_counter() - started,
            )
        turn = self._accept_result(result, command)
        if result.outcome == "unverified" and self.unresolved:
            try:
                turn = self._reconcile()
            except (RuntimeError, OSError, ValueError, TypeError, LookupError) as exc:
                turn.text += f"\nReconciliation unavailable ({type(exc).__name__}); mutations remain blocked."
        if command.operation == "restart" and turn.result is not None:
            confirmed = self._confirm_restart_from_readback(command, turn.result, started, before)
            if confirmed is not turn.result:
                turn = self._accept_result(confirmed, command)
        turn.bridge_seconds = time.perf_counter() - started
        return turn

    def _interpret(self, text, previous=None):
        started = time.perf_counter()
        interpretation = self.interpreter.interpret(text, self.snapshot, previous)
        elapsed = time.perf_counter() - started
        if interpretation.outcome == "command" and interpretation.command:
            turn = self._execute(interpretation.command)
        elif interpretation.outcome == "clarification":
            self.pending = Pending(
                self.snapshot.instance_id, self.snapshot.session_id, interpretation
            )
            lines = ["Clarification required: " + interpretation.reason]
            lines.extend(
                f"  {i}. {choice.label}" for i, choice in enumerate(interpretation.choices, 1)
            )
            turn = Turn("clarification", "\n".join(lines))
        else:
            turn = Turn("rejected", interpretation.reason)
        turn.interpretation = interpretation
        turn.interpretation_seconds = elapsed
        return turn

    def submit(self, text):
        if self._busy:
            return Turn("rejected", "Another command is in progress.")
        self._busy = True
        started = time.perf_counter()
        try:
            turn = self._submit(text.strip())
        except (RuntimeError, OSError, ValueError, TypeError, LookupError) as exc:
            # Never render arbitrary server bodies or credentials in exceptions.
            turn = Turn(
                "rejected",
                f"Connection or interpretation unavailable ({type(exc).__name__}). "
                "Check bridge setup and TYPESAFE_API_KEY; help and status remain available.",
            )
        finally:
            self._busy = False
        turn.elapsed = time.perf_counter() - started
        return turn

    def _submit(self, text):
        lower = text.casefold()
        if isinstance(self.pending, PendingSync):
            text = {"no": "1", "yes": "2", "not sure": "3", "unsure": "3"}.get(lower, text)
        selection = text.isdecimal()
        pending = self.pending
        if not selection:
            self.pending = None
        if lower == "help":
            return Turn("utility", help_text())
        if not text:
            return Turn("utility", "")
        if lower == "reconcile":
            return self._reconcile()
        try:
            snapshot = self._refresh()
        except Exception:
            self._sync_reconfirm = True
            if lower == "status":
                return Turn(
                    "utility",
                    f"Disconnected: enable EvilGenius in Suite {SUPPORTED_LIVE}. "
                    f"Unresolved execution: {self.unresolved or 'none'}",
                )
            raise
        if lower == "status":
            recording_reason = snapshot.capabilities.get("recording_reason") or (
                "no reported blocker" if snapshot.recording is False else "reason unavailable"
            )
            return Turn(
                "utility",
                f"Instance {snapshot.instance_id}; Live {snapshot.live_version}; "
                f"Python {snapshot.python_version}; session {snapshot.session_id}\n"
                f"Ready: {snapshot.ready}; playing: {snapshot.playing}; position: {snapshot.song_time}; "
                f"recording: {snapshot.recording}; tempo governed: {snapshot.tempo_governed}; "
                f"transport governed: {snapshot.transport_governed}\n"
                f"Recording guard: {recording_reason}\n"
                f"Native sync evidence: tempo governed={snapshot.capabilities.get('native_tempo_governed')}; "
                f"transport governed={snapshot.capabilities.get('native_transport_governed')}\n"
                f"Unresolved execution: {self.unresolved or 'none'}\n"
                f"Sync declaration: {snapshot.capabilities.get('sync_declaration') or 'not answered'}"
                f"; reconfirm required: {self._sync_reconfirm}\n" + "\n".join(snapshot.reasons),
            )
        if lower == "tracks":
            lines = []
            for track in snapshot.tracks:
                if not track.eligible:
                    continue
                controls = ", ".join(
                    f"{name}={show_value(c.value, c.unit)} "
                    f"(available={c.available}, enabled={c.enabled}, automation={c.automation})"
                    for name, c in track.controls.items()
                )
                lines.append(f"{target_label(track.ref, snapshot)} ({track.kind}): {controls}")
            return Turn("utility", "\n".join(lines) or "No eligible tracks.")
        if lower == "sync":
            return self._prompt_sync()
        if self.unresolved:
            return Turn(
                "unverified",
                f"Mutations blocked by unresolved request {self.unresolved}; use reconcile.",
            )
        if selection:
            if (
                not pending
                or pending != self.pending
                or (pending.instance_id, pending.session_id)
                != (snapshot.instance_id, snapshot.session_id)
            ):
                return Turn("rejected", "No valid pending choice; submit a new command.")
            if isinstance(pending, PendingSync):
                return self._answer_sync(pending, int(text) - 1)
            choices = pending.interpretation.choices
            index = int(text) - 1
            if index < 0 or index >= len(choices):
                return Turn("clarification", f"Choose a number from 1 to {len(choices)}.")
            choice = choices[index]
            self.pending = None
            if choice.target and not any(
                t.ref == choice.target and t.eligible for t in snapshot.tracks
            ):
                return Turn("rejected", "Selected target was deleted or replaced.")
            if choice.command:
                return self._execute(choice.command)
            if choice.request:
                return self._interpret(choice.request, choice.target or self.previous_target)
            return Turn("clarification", "Supply the missing argument in a new command.")
        if lower == "undo":
            return self._execute(Command(str(uuid4()), snapshot.session_id, "undo"))
        return self._interpret(text, self.previous_target)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Persistent Jev–Live terminal; no desktop automation"
    )
    parser.add_argument("--once", help="Submit one request and exit")
    parser.add_argument(
        "--disposable-session",
        help="Confirm this exact session is a saved disposable set before enabling verification mutations",
    )
    args = parser.parse_args(argv)
    from .bridge import BridgeClient
    from .interpreter import Interpreter

    bridge = BridgeClient()
    terminal = Terminal(bridge, Interpreter())
    try:
        if args.disposable_session:
            terminal._observe(
                bridge.confirm_disposable(
                    args.disposable_session, "I saved my work and this is a disposable Live set"
                )
            )
        if args.once is not None:
            turn = terminal.submit(args.once)
            print(turn.text)
            return 0 if turn.outcome in ("applied", "no_change", "utility") else 1
        print("evil-genius — help, tracks, status; quit exits. No GUI control.")
        while True:
            try:
                text = input("live> ")
            except (EOFError, KeyboardInterrupt):
                print()
                break
            if text.strip().casefold() in ("quit", "exit"):
                break
            try:
                turn = terminal.submit(text)
                print(turn.text)
            except KeyboardInterrupt:
                print(
                    "Interrupted. Any dispatched command remains unresolved; use status/reconcile, never replay."
                )
    finally:
        bridge.close()
    return 0
