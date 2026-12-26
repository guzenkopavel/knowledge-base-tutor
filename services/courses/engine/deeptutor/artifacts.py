"""Import pinned Book Engine data as plain, verified structures.

The caller supplies an independently authorized source. No native HTML, code,
rendered pages, or answer keys are passed to a learner-facing source.
"""
import math
import re
from fractions import Fraction
from itertools import pairwise


class ArtifactRejected(ValueError):
    """A bounded reason suitable for the private import report."""


def _require(condition, reason):
    if not condition:
        raise ArtifactRejected(reason)


def _plain(value, limit=1000):
    _require(isinstance(value, str) and 0 < len(value.strip()) <= limit and
             not re.search(r"[<>`\x00-\x1f]|(?:javascript|data|https?)\s*:", value, re.IGNORECASE), "unsafe_text")
    return value.strip()


def _numbers(values):
    _require(isinstance(values, list) and 2 <= len(values) <= 500 and all(
        type(v) in (int, float) and abs(v) <= 10**12 and math.isfinite(v) for v in values), "invalid_series")
    return values


def import_timeline(payload, source):
    """Match Book timeline date/title pairs to every authorized source event.

    Book drops source IDs and may truncate to eight events. Descriptions are
    generated prose and never determine the source identity or the public rows.
    """
    _require(isinstance(source, dict) and set(source) == {"kind", "timeBase", "events"}
             and source["kind"] == "case.events" and source["timeBase"] == "local-clock", "invalid_source")
    events = source["events"]
    _require(isinstance(events, list) and 1 <= len(events) <= 500, "invalid_source")
    clean = []
    for event in events:
        _require(isinstance(event, dict) and set(event) == {"id", "time", "label"}, "invalid_source")
        ident, time, label = _plain(event["id"], 128), _plain(event["time"], 16), _plain(event["label"], 160)
        _require(re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", time), "invalid_clock")
        clean.append({"id": ident, "time": time, "label": label})
    _require(len({e["id"] for e in clean}) == len(clean) and
             len({(e["time"], e["label"]) for e in clean}) == len(clean) and
             all(a["time"] <= b["time"] for a, b in pairwise(clean)), "ambiguous_source")
    _require(isinstance(payload, dict) and isinstance(payload.get("events"), list), "invalid_timeline")
    rows = payload["events"]
    _require(len(rows) == len(clean), "incomplete_timeline")
    for row, event in zip(rows, clean, strict=True):
        _require(isinstance(row, dict) and _plain(row.get("date"), 16) == event["time"]
                 and _plain(row.get("title"), 160) == event["label"], "unmatched_event")
    return {"kind": "case.events", "timeBase": "local-clock", "events": clean}, {
        "kind": "timeline", "matchedIds": [e["id"] for e in clean]}


_LABELS = {
    "координата, м": "position", "положение, м": "position", "position, m": "position",
    "пройденный путь, м": "distance", "путь, м": "distance", "distance, m": "distance",
}


def import_chart(payload, source):
    """Validate numeric axes and each labelled series against the same motion."""
    _require(isinstance(source, dict) and set(source) == {"kind", "units", "t", "x"}
             and source["kind"] == "motion.linear" and source["units"] == ["s", "m"], "invalid_source")
    times, positions = _numbers(source["t"]), _numbers(source["x"])
    _require(len(times) == len(positions) and times[0] == 0 and
             all(a < b for a, b in pairwise(times)), "invalid_time")
    exact_positions = [Fraction(str(v)) for v in positions]
    distance = [Fraction()]
    for a, b in pairwise(exact_positions):
        distance.append(distance[-1] + abs(b - a))
    _require(isinstance(payload, dict) and payload.get("type") == "line" and
             isinstance(payload.get("data"), dict), "unsupported_chart")
    data = payload["data"]
    _require(_numbers(data.get("labels")) == times and isinstance(data.get("datasets"), list)
             and 1 <= len(data["datasets"]) <= 2, "invalid_axis")
    quantities = []
    for series in data["datasets"]:
        _require(isinstance(series, dict), "invalid_series")
        label = _plain(series.get("label"), 80).lower()
        quantity = _LABELS.get(label)
        _require(quantity and quantity not in quantities, "unknown_quantity")
        values = [Fraction(str(v)) for v in _numbers(series.get("data"))]
        _require(values == (exact_positions if quantity == "position" else distance),
                 "quantity_mismatch")
        quantities.append(quantity)
    return {"kind": "motion.linear", "units": ["s", "m"], "t": list(times), "x": list(positions)}, {
        "kind": "chart", "quantities": quantities}


def import_quiz(item):
    """Return a plain question and a separate private key for the checker.

    The caller must keep the second result in its private validation store.
    Coding and other unsupported question types are rejected.
    """
    _require(isinstance(item, dict), "invalid_quiz")
    kind = item.get("question_type", "written")
    _require(kind in ("written", "short_answer", "choice"), "unsupported_question")
    question = _plain(item.get("question"), 2000)
    answer = _plain(item.get("correct_answer"), 1000)
    options = item.get("options") or {}
    _require(isinstance(options, dict), "invalid_options")
    public = {"question": question, "type": kind}
    if kind == "choice":
        _require(2 <= len(options) <= 8 and all(isinstance(k, str) and re.fullmatch(r"[A-H]", k)
                                             for k in options) and answer in options, "invalid_options")
        public["options"] = {k: _plain(v, 500) for k, v in options.items()}
    else:
        _require(not options, "unexpected_options")
    private = {"correct_answer": answer}
    if item.get("explanation"):
        private["explanation"] = _plain(item["explanation"], 2000)
    return public, private
