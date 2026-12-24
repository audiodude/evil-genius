"""Measure the production terminal against a frozen corpus and real Live state.

Fixtures are deliberately not generated through an expanded mutation API. Prepare the
named disposable fixture manually; mismatches are reported, never silently omitted.
"""

import argparse
import hashlib
import json
import math
import time
from pathlib import Path

from .contracts import supported_live
from .terminal import Terminal


def fingerprint(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def controls(snapshot):
    values = {}
    for track in snapshot.tracks:
        for name, control in track.controls.items():
            values[(track.ref.track_id, name)] = control
    values[(None, "tempo")] = snapshot.tempo
    return values


def resolve(snapshot, name):
    if name is None:
        return None
    matches = [t for t in snapshot.tracks if t.name == name]
    if len(matches) != 1:
        raise ValueError(f"Fixture needs exactly one track named {name!r}; found {len(matches)}")
    return matches[0].ref.track_id


def close(actual, expected, tolerance=0):
    if isinstance(actual, bool) or isinstance(expected, bool):
        return type(actual) is type(expected) and actual == expected
    if isinstance(actual, (int, float)) and isinstance(expected, (int, float)):
        return math.isfinite(actual) and abs(actual - expected) <= tolerance
    return actual == expected


def check_conditions(snapshot, conditions):
    failures = []
    state = controls(snapshot)
    for condition in conditions:
        try:
            key = (resolve(snapshot, condition.get("track")), condition["control"])
            control = state[key]
            field = condition.get("field", "value")
            observed = getattr(control, field)
            tolerance = control.tolerance if field == "value" else 0
            if not close(observed, condition["equals"], tolerance):
                failures.append(f"{condition}: observed {observed!r}")
        except (ValueError, KeyError, AttributeError) as exc:
            failures.append(str(exc))
    return failures


def changed_controls(before, after):
    a, b = controls(before), controls(after)
    changes = []
    for key in a.keys() | b.keys():
        if key not in a or key not in b or a[key].raw != b[key].raw:
            changes.append(
                {
                    "track_id": key[0],
                    "control": key[1],
                    "before_raw": a[key].raw if key in a else None,
                    "after_raw": b[key].raw if key in b else None,
                }
            )
    return changes


def summarize(rows, corpus, digest):
    supported = [r for r in rows if r["category"] == "supported"]
    completed = [r for r in supported if r["correct"] and r["outcome"] in ("applied", "no_change")]
    latencies = sorted(r["elapsed"] for r in completed)
    p95 = latencies[math.ceil(0.95 * len(latencies)) - 1] if latencies else None
    wrong = sum(bool(r.get("wrong_mutation")) for r in rows)
    counts = {
        outcome: sum(r["outcome"] == outcome for r in rows)
        for outcome in sorted({r["outcome"] for r in rows})
    }
    total_corpus = len(corpus["cases"])
    total_supported = sum(c["category"] == "supported" for c in corpus["cases"])
    rate = len(completed) / total_supported if total_supported else 0.0
    return {
        "corpus": corpus["label"],
        "corpus_sha256": digest,
        "samples": len(rows),
        "corpus_samples": total_corpus,
        "unrun_samples": total_corpus - len(rows),
        "supported_samples": len(supported),
        "corpus_supported_samples": total_supported,
        "automatic_correct": len(completed),
        "automatic_correct_rate": rate,
        "warm_verified_latency_samples": len(latencies),
        "warm_verified_p95_seconds": p95,
        "wrong_mutations": wrong,
        "outcomes": counts,
        "clarification_rate": counts.get("clarification", 0) / len(rows) if rows else None,
        "models": sorted({r["model"] for r in rows if r.get("model")}),
        "live_versions": sorted({r["live_version"] for r in rows if r.get("live_version")}),
        "track_counts": sorted({r["track_count"] for r in rows if "track_count" in r}),
        "release_pass": bool(
            len(rows) == total_corpus
            and all(r["correct"] for r in rows)
            and rate >= 0.95
            and wrong == 0
            and p95 is not None
            and p95 <= 4
            and any(r.get("track_count") == 64 for r in rows)
        ),
        "rows": rows,
    }


def run_case(terminal, case):
    row = {
        "id": case["id"],
        "category": case["category"],
        "request": case["request"],
        "outcome": "not_run",
        "correct": False,
        "wrong_mutation": False,
        "elapsed": 0.0,
        "model": None,
        "failures": [],
    }
    observation_started = time.monotonic()
    before = terminal.bridge.snapshot()
    row.update(live_version=before.live_version, track_count=sum(t.eligible for t in before.tracks))
    row["sync_declaration"] = before.capabilities.get("sync_declaration")
    if not supported_live(before.live_version):
        row["failures"] = ["Connected Live version is not the acceptance target"]
        return row
    failures = check_conditions(before, case.get("before", []))
    if row["track_count"] != case["track_count"]:
        failures.append(f"Fixture requires {case['track_count']} eligible tracks")
    for name, expected in case.get("state", {}).items():
        if name not in ("recording", "tempo_governed", "transport_governed", "playing"):
            raise ValueError("Unsupported fixture state condition")
        if getattr(before, name) is not expected:
            failures.append(
                f"Fixture {name}: expected {expected}, observed {getattr(before, name)}"
            )
    if failures:
        row["outcome"] = "fixture_mismatch"
        row["failures"] = failures
        return row
    terminal._observe(before)
    if "previous_target" in case:
        # Install memory only by a real successful targeted command, not by assignment.
        prime = terminal.submit(case["previous_target"])
        if prime.outcome not in ("applied", "no_change"):
            row["outcome"] = "fixture_mismatch"
            row["failures"] = ["Previous-target priming failed: " + prime.text]
            return row
        observation_started = time.monotonic()
        before = terminal.bridge.snapshot()
    for request in case.get("prefix", []):
        prefix = terminal.submit(request)
        if prefix.outcome not in ("applied", "no_change", "utility"):
            row["outcome"] = "fixture_mismatch"
            row["failures"] = ["Sequence prefix failed: " + prefix.text]
            return row
    turn = terminal.submit(case["request"])
    row.update(
        outcome=turn.outcome,
        elapsed=turn.elapsed,
        interpretation_seconds=turn.interpretation_seconds,
        bridge_seconds=turn.bridge_seconds,
        reason=turn.text,
        model=turn.interpretation.model if turn.interpretation else None,
    )
    after = terminal.bridge.snapshot()  # independent observation, not a successful API call claim
    observation_seconds = time.monotonic() - observation_started
    if (before.instance_id, before.session_id) != (after.instance_id, after.session_id):
        row["failures"] = ["Instance/session changed during acceptance case"]
        row["outcome"] = "unverified"
        return row
    effects = changed_controls(before, after)
    row["observed_changes"] = effects
    expected = case["expect"]
    failures = []
    if turn.outcome not in expected["outcomes"]:
        failures.append(f"Unexpected outcome {turn.outcome}")
    failures.extend(check_conditions(after, expected.get("after", [])))
    allowed = {(resolve(before, c.get("track")), c["control"]) for c in expected.get("after", [])}
    unexpected = [e for e in effects if (e["track_id"], e["control"]) not in allowed]
    if unexpected:
        failures.append("Unexpected control changes: " + json.dumps(unexpected))
    wrong_transport = False
    operation = expected.get("operation")
    if operation in ("play", "stop", "restart"):
        row["observed_transport"] = {
            "before": {"playing": before.playing, "song_time": before.song_time},
            "after": {"playing": after.playing, "song_time": after.song_time},
            "observation_seconds": observation_seconds,
        }
        # Normal forward progress while already playing is not a mutation when
        # Jev clarifies and never dispatches a transport command.
        transport_changed = before.playing is not after.playing or (
            before.song_time != after.song_time
            and (before.playing is not True or after.playing is not True or turn.result is not None)
        )
        values = (before.song_time, after.song_time, before.tempo.value, after.tempo.value)
        if not all(type(value) in (int, float) and math.isfinite(value) for value in values):
            failures.append("Independent transport-position observation is unavailable")
        else:
            origin = 0.0 if operation == "restart" else before.song_time
            advancing = before.playing is True or after.playing is True
            progression = observation_seconds * max(before.tempo.value, after.tempo.value) / 60
            limit = origin + (progression if advancing else 0) + 1e-6
            if not origin <= after.song_time <= limit:
                failures.append(
                    f"Independent song-position transition failed: {after.song_time} "
                    f"outside [{origin}, {limit}]"
                )
                wrong_transport = transport_changed
    if "playing" in expected and after.playing is not expected["playing"]:
        failures.append(f"Playing expected {expected['playing']}, observed {after.playing}")
        if operation in ("play", "stop", "restart") and type(after.playing) is bool:
            wrong_transport = wrong_transport or transport_changed
    if "operation" in expected and (
        not turn.result or turn.result.operation != expected["operation"]
    ):
        failures.append("Resolved operation does not match expected operation")
    row["wrong_mutation"] = bool(unexpected or (effects and failures) or wrong_transport)
    row["correct"] = not failures
    row["failures"] = failures
    if (
        turn.result
        and turn.result.outcome == "applied"
        and turn.result.undo_record
        and turn.result.undo_record.request_id == turn.result.request_id
    ):
        restoration = terminal.submit("undo")
        restored = terminal.bridge.snapshot()
        restoration_changes = changed_controls(before, restored)
        row["restoration"] = {"outcome": restoration.outcome, "raw_mismatches": restoration_changes}
        if restoration.outcome not in ("applied", "no_change") or restoration_changes:
            row["correct"] = False
            row["failures"].append("Raw before-state restoration not verified; stop acceptance")
    return row


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("corpus", type=Path)
    parser.add_argument(
        "--freeze", action="store_true", help="Create a non-overwritable SHA256 freeze manifest"
    )
    parser.add_argument(
        "--case", action="append", dest="cases", help="Run named case(s) for the prepared fixture"
    )
    parser.add_argument(
        "--disposable-session", help="Exact session ID confirmed disposable; required for mutation"
    )
    parser.add_argument(
        "--sync-declaration",
        choices=("no", "yes", "unsure"),
        help="Explicit current-session user declaration covering Link, Tempo Follower, and incoming/outgoing MIDI sync",
    )
    parser.add_argument("--output", type=Path, default=Path("acceptance-results.json"))
    args = parser.parse_args(argv)
    corpus = json.loads(args.corpus.read_text())
    digest = fingerprint(args.corpus)
    manifest = args.corpus.with_suffix(".sha256")
    if args.freeze:
        with manifest.open("x") as stream:
            stream.write(digest + "\n")
        print(f"Frozen {corpus['label']}: {digest}; {len(corpus['cases'])} cases")
        return 0
    if not manifest.exists() or manifest.read_text().strip() != digest:
        parser.error("Corpus is not frozen or differs from its freeze manifest")
    if not args.disposable_session:
        parser.error(
            "Confirm a disposable session with --disposable-session after inspecting status"
        )
    from .bridge import BridgeClient
    from .interpreter import Interpreter

    bridge = BridgeClient()
    rows = []
    try:
        initial = bridge.snapshot()
        if initial.session_id != args.disposable_session:
            parser.error("Disposable confirmation does not match connected session")
        initial = bridge.confirm_disposable(
            args.disposable_session, "I saved my work and this is a disposable Live set"
        )
        if args.sync_declaration:
            initial = bridge.declare_sync(initial.session_id, args.sync_declaration)
        terminal = Terminal(bridge, Interpreter())
        # Warm model/connection without mutation; startup is not warm command latency.
        warm_start = time.perf_counter()
        terminal.submit("help")
        terminal.interpreter.interpret("What color should my wallpaper be?", initial, None)
        warmup = time.perf_counter() - warm_start
        selected = [c for c in corpus["cases"] if not args.cases or c["id"] in args.cases]
        if args.cases and set(args.cases) - {c["id"] for c in selected}:
            parser.error("Unknown acceptance case ID")
        for case in selected:
            if bridge.snapshot().session_id != initial.session_id:
                break
            try:
                row = run_case(terminal, case)
            except (RuntimeError, OSError, ValueError, TypeError, LookupError) as exc:
                row = {
                    "id": case["id"],
                    "category": case["category"],
                    "outcome": "error",
                    "correct": False,
                    "wrong_mutation": False,
                    "elapsed": 0.0,
                    "failures": [type(exc).__name__],
                }
            rows.append(row)
            report = summarize(rows, corpus, digest)
            report["warmup_seconds"] = warmup
            args.output.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
            print(f"{row['id']}: {row['outcome']}, correct={row['correct']}")
            if (
                row["outcome"] in ("unverified", "error")
                or row["wrong_mutation"]
                or (row.get("restoration") and row["restoration"]["raw_mismatches"])
            ):
                break
        print(
            json.dumps(
                {k: v for k, v in summarize(rows, corpus, digest).items() if k != "rows"}, indent=2
            )
        )
    finally:
        bridge.close()
    return 0 if summarize(rows, corpus, digest)["release_pass"] else 1
