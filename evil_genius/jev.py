"""Small, bounded client for https://docs.typesafe.ai/api (no SDK dependency)."""

from __future__ import annotations

import json
import math
import os
import time
from dataclasses import dataclass
from urllib import error, request

MODEL = "jev-1.13.0"
ENDPOINT = "https://api.typesafe.ai/v1/systemone"


class JevError(RuntimeError):
    """An actionable, credential-safe interpretation failure."""


@dataclass(frozen=True)
class Decision:
    choice: str
    probabilities: dict[str, float]
    confidence: float

    @property
    def probability(self) -> float:
        return self.probabilities[self.choice]

    @property
    def margin(self) -> float:
        return self.probability - max(
            (p for key, p in self.probabilities.items() if key != self.choice),
            default=0.0,
        )


@dataclass(frozen=True)
class JevResponse:
    model: str
    answers: dict[str, Decision]
    elapsed: float


def choice(instructions: str, criteria: dict) -> dict:
    if not 2 <= len(criteria) <= 255:
        raise ValueError("A Jev choice requires between 2 and 255 grounded options.")
    return {"type": "choice", "instructions": instructions, "criteria": criteria}


def _probability(value) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
        and 0 <= value <= 1
    )


def parse_response(payload: dict, questions: dict, elapsed: float) -> JevResponse:
    """Reject ungrounded, incomplete or internally inconsistent API responses."""
    if not isinstance(payload, dict) or payload.get("model") != MODEL:
        raise JevError("TypeSafe did not return the pinned jev-1.13.0 model; no command created.")
    answers = payload.get("answers")
    if not isinstance(answers, dict) or set(answers) != set(questions):
        raise JevError("TypeSafe returned an incomplete decision response; no command created.")
    decisions = {}
    for name, question in questions.items():
        answer = answers[name]
        if not isinstance(answer, dict) or answer.get("type") != "choice":
            raise JevError("TypeSafe returned an invalid decision type; no command created.")
        probabilities = answer.get("probabilities")
        selected = answer.get("choice")
        confidence = answer.get("confidence")
        if (
            not isinstance(probabilities, dict)
            or set(probabilities) != set(question["criteria"])
            or not isinstance(selected, str)
            or selected not in probabilities
            or not all(_probability(p) for p in probabilities.values())
            or not _probability(confidence)
            # Real Jev responses quantize probabilities to hundredths; sums
            # of 0.99/1.01 occur. Retain those probabilities, never inflate a
            # winner by normalizing. Reject errors beyond bounded rounding.
            or not math.isclose(
                sum(probabilities.values()),
                1.0,
                abs_tol=min(0.02, 0.005 * len(probabilities)) + 1e-9,
            )
            or probabilities[selected] < max(probabilities.values())
        ):
            raise JevError(
                "TypeSafe returned an invalid probability distribution; no command created."
            )
        decisions[name] = Decision(selected, probabilities, confidence)
    return JevResponse(payload["model"], decisions, elapsed)


class _NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Never forward a bearer credential to a redirected host.
        return None


class JevClient:
    def __init__(self, api_key: str | None = None, timeout: float = 8.0):
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("TypeSafe timeout must be positive and finite.")
        self._api_key = api_key
        self.timeout = timeout
        self._opener = request.build_opener(_NoRedirect())
        self.elapsed = 0.0
        self.calls = 0

    def ensure_credentials(self) -> None:
        if not (self._api_key or os.environ.get("TYPESAFE_API_KEY", "").strip()):
            raise JevError(
                "Set TYPESAFE_API_KEY in the environment to enable real Jev interpretation. "
                "No model evaluation was performed."
            )

    def decide(self, state: dict, questions: dict) -> JevResponse:
        self.ensure_credentials()
        key = self._api_key or os.environ["TYPESAFE_API_KEY"].strip()
        body = json.dumps(
            {"state": state, "model": MODEL, "questions": questions},
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
        ).encode("utf-8")
        req = request.Request(
            ENDPOINT,
            data=body,
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            method="POST",
        )
        started = time.perf_counter()
        self.calls += 1
        try:
            with self._opener.open(req, timeout=self.timeout) as response:
                raw = response.read(2_000_001)
            if len(raw) > 2_000_000:
                raise JevError("TypeSafe response exceeded the bounded response size.")
            payload = json.loads(raw)
        except error.HTTPError as exc:
            if exc.code in (401, 403):
                message = (
                    "TypeSafe rejected the credentials; check TYPESAFE_API_KEY and account access."
                )
            elif exc.code == 429:
                message = "TypeSafe rate limit reached; no command created. Try again later."
            else:
                message = f"TypeSafe HTTP failure ({exc.code}); no command created."
            raise JevError(message) from None
        except (error.URLError, TimeoutError, OSError):
            raise JevError(
                "TypeSafe network request failed or timed out; no command created."
            ) from None
        except (ValueError, UnicodeError):
            raise JevError("TypeSafe returned invalid JSON; no command created.") from None
        finally:
            duration = time.perf_counter() - started
            self.elapsed += duration
        return parse_response(payload, questions, duration)
