"""Real, read-only Jev evaluation; this is NOT terminal-to-Live acceptance."""

import argparse
import hashlib
import json
import math
import sys
import time
from collections import Counter
from dataclasses import asdict
from pathlib import Path

from .contracts import ControlState, LiveSnapshot, TargetRef, TrackState
from .interpreter import ConfidenceGates, Interpreter
from .jev import MODEL, JevClient, JevError


def load_corpus(path):
    raw = Path(path).read_bytes()
    corpus = json.loads(raw)
    if not isinstance(corpus, dict) or corpus.get("split") not in ("development", "holdout"):
        raise ValueError("Corpus must explicitly declare split=development or split=holdout.")
    if corpus["split"] == "holdout" and not corpus.get("frozen_at"):
        raise ValueError("Freeze and date the holdout corpus before evaluating it.")
    if not isinstance(corpus.get("cases"), list) or not corpus["cases"]:
        raise ValueError("Corpus requires a nonempty cases list.")
    ids = set()
    for case in corpus["cases"]:
        if not isinstance(case, dict) or not isinstance(case.get("id"), str) or case["id"] in ids:
            raise ValueError("Each evaluation case needs a unique string id.")
        ids.add(case["id"])
        if case.get("category") not in ("supported", "ambiguous", "unsupported"):
            raise ValueError("Case category must be supported, ambiguous, or unsupported.")
        if not isinstance(case.get("request"), str) or not case["request"].strip():
            raise ValueError("Each evaluation case requires request text.")
        if case.get("fixture") not in corpus.get("fixtures", {}):
            raise ValueError("Case refers to an unknown fixture.")
        expected = case.get("expected", {})
        if expected.get("outcome") not in ("command", "clarification", "rejected"):
            raise ValueError("Each case requires an expected interpretation outcome.")
        if case["category"] == "supported" and expected["outcome"] != "command":
            raise ValueError("Supported cases must measure automatic command completion.")
        if expected["outcome"] == "command" and "operation" not in expected:
            raise ValueError("Expected commands must specify the operation.")
    corpus["sha256"] = hashlib.sha256(raw).hexdigest()
    return corpus


def fixture_snapshot(data):
    """Build declared synthetic context only; never connect to or mutate Live."""
    session = data.get("session_id", "evaluation-session")
    tracks = []
    for index, item in enumerate(data["tracks"]):
        kind = item.get("kind", "audio")
        eligible = kind in ("audio", "midi") and item.get("eligible", True)
        controls = {}
        for name, unit, default in (
            ("volume", "dB", -12.0),
            ("pan", "pan_points", 0.0),
            ("mute", "bool", False),
            ("solo", "bool", False),
        ):
            available = item.get("audio_controls", True) if name in ("volume", "pan") else True
            controls[name] = ControlState(
                value=item.get(name, default), unit=unit, available=available, enabled=available
            )
        tracks.append(
            TrackState(
                TargetRef(session, item.get("id", f"track-{index + 1}")),
                item["name"],
                kind,
                item.get("hierarchy", []),
                controls,
                item.get("pan_mode", "stereo"),
                eligible,
            )
        )
    fill_to = data.get("fill_to", len(tracks))
    if not isinstance(fill_to, int) or not len(tracks) <= fill_to <= 64:
        raise ValueError("Synthetic fixtures may contain at most 64 tracks.")
    while len(tracks) < fill_to:
        number = len(tracks) + 1
        tracks.append(
            TrackState(
                TargetRef(session, f"filler-{number}"),
                f"Fixture {number:02d}",
                "audio",
                eligible=True,
            )
        )
    return LiveSnapshot(
        "synthetic-evaluation-only",
        session,
        "synthetic; no Live connection",
        tracks=tracks,
        tempo=ControlState(value=data.get("tempo", 120.0), unit="BPM"),
    )


def command_summary(command):
    if command is None:
        return None
    result = {key: value for key, value in asdict(command).items() if value is not None}
    result.pop("request_id")
    result.pop("session_id")
    if command.target is not None:
        result["target"] = command.target.track_id
    return result


def matches_expected(result, expected):
    if not result.model or result.outcome != expected["outcome"]:
        return False
    if result.outcome != "command":
        return result.command is None
    actual = command_summary(result.command)
    return actual is not None and all(
        actual.get(key) == value for key, value in expected.items() if key != "outcome"
    )


def percentile95(samples):
    if not samples:
        return None
    return sorted(samples)[max(0, math.ceil(0.95 * len(samples)) - 1)]


def evaluate(corpus, interpreter=None):
    interpreter = interpreter if interpreter is not None else Interpreter()
    ensure_credentials = getattr(interpreter.client, "ensure_credentials", None)
    if ensure_credentials:
        ensure_credentials()
    started = time.perf_counter()
    rows = []
    for case in corpus["cases"]:
        snapshot = fixture_snapshot(corpus["fixtures"][case["fixture"]])
        previous = None
        if case.get("previous_target"):
            previous = TargetRef(
                case.get("previous_session", snapshot.session_id), case["previous_target"]
            )
        result = interpreter.interpret(case["request"], snapshot, previous)
        rows.append(
            {
                "id": case["id"],
                "category": case["category"],
                "fixture": case["fixture"],
                "track_count": len(snapshot.tracks),
                "expected": case["expected"],
                "outcome": result.outcome,
                "command": command_summary(result.command),
                "correct": interpreter.last_error is None
                and matches_expected(result, case["expected"]),
                "reason": result.reason,
                "evaluation_error": interpreter.last_error,
                "model": result.model or None,
                "confidence": result.confidence,
                "seconds": result.elapsed,
                "jev_network_seconds": interpreter.last_network_elapsed,
                "jev_calls": interpreter.last_calls,
            }
        )
    by_category = {}
    for category in ("supported", "ambiguous", "unsupported"):
        cases = [row for row in rows if row["category"] == category]
        by_category[category] = {
            "count": len(cases),
            "correct": sum(row["correct"] for row in cases),
            "outcomes": dict(Counter(row["outcome"] for row in cases)),
            "accuracy": sum(row["correct"] for row in cases) / len(cases) if cases else None,
        }
    supported = [row for row in rows if row["category"] == "supported"]
    return {
        "kind": "read-only-real-jev-interpretation",
        "split": corpus["split"],
        "corpus_sha256": corpus.get("sha256"),
        "frozen_at": corpus.get("frozen_at"),
        "model_requested": MODEL,
        "models_responded": sorted({row["model"] for row in rows if row["model"]}),
        "gates": asdict(interpreter.gates),
        "gates_calibrated": False,
        "count": len(rows),
        "correct": sum(row["correct"] for row in rows),
        "evaluation_errors": sum(row["evaluation_error"] is not None for row in rows),
        "supported_automatic_correct_rate": sum(row["correct"] for row in supported)
        / len(supported)
        if supported
        else None,
        "wrong_automatic_commands": sum(
            row["outcome"] == "command" and not row["correct"] for row in rows
        ),
        "clarifications": sum(row["outcome"] == "clarification" for row in rows),
        "rejections": sum(row["outcome"] == "rejected" for row in rows),
        "timeouts_or_network_failures": sum(
            "network request failed" in row["reason"] for row in rows
        ),
        "total_seconds": time.perf_counter() - started,
        "all_outcomes_p95_seconds": percentile95([row["seconds"] for row in rows]),
        "automatic_commands_p95_seconds": percentile95(
            [row["seconds"] for row in rows if row["outcome"] == "command"]
        ),
        "categories": by_category,
        "cases": rows,
        "limitations": [
            "Synthetic state, not a Live bridge or mutation/readback benchmark.",
            "No terminal-to-verified-Live latency or release acceptance is established.",
            "Development examples may tune gates; frozen held-out cases must remain separate.",
            "Confidence gates remain uncalibrated until separately justified by development results.",
        ],
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "corpus", help="Explicitly labeled development or frozen holdout JSON corpus"
    )
    parser.add_argument("--timeout", type=float, default=8.0)
    defaults = ConfidenceGates()
    parser.add_argument("--confidence", type=float, default=defaults.confidence)
    parser.add_argument("--probability", type=float, default=defaults.probability)
    parser.add_argument("--margin", type=float, default=defaults.margin)
    args = parser.parse_args(argv)
    try:
        corpus = load_corpus(args.corpus)
        interpreter = Interpreter(
            JevClient(timeout=args.timeout),
            ConfidenceGates(args.confidence, args.probability, args.margin),
        )
        report = evaluate(corpus, interpreter)
    except JevError as exc:
        print(
            json.dumps({"outcome": "blocked", "reason": str(exc), "model_requested": MODEL}),
            file=sys.stderr,
        )
        return 2
    except (ValueError, KeyError, TypeError, OSError):
        # Do not echo paths, fixture contents or credentials on invalid local input.
        reason = (
            "Evaluation setup failed; check the labeled corpus and confidence-gate configuration."
        )
        print(
            json.dumps({"outcome": "blocked", "reason": reason, "model_requested": MODEL}),
            file=sys.stderr,
        )
        return 2
    print(json.dumps(report, indent=2, allow_nan=False))
    return 0 if report["correct"] == report["count"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
