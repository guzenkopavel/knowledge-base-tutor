import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import review


def test_real_example_guard_distinguishes_lexical_coverage():
    accepted = review.probe_example("The weather is warm today.")
    paraphrase = review.probe_example("A clear sky brings a gentle breeze.")
    assert accepted["accepted"] and accepted["weatherTokenMatched"]
    assert not paraphrase["accepted"] and paraphrase["sentenceMatched"]
    assert paraphrase["broaderWeatherHint"] and not paraphrase["weatherTokenMatched"]


def test_broader_hint_is_not_an_acceptance_rule():
    # A lexical hint cannot establish polarity or distinguish quoted examples.
    result = review.probe_example("There is no rain today.")
    assert result["accepted"]
    assert set(result) == {"accepted", "sentenceMatched", "weatherTokenMatched",
                           "wordCount", "broaderWeatherHint"}


def test_progress_and_metrics_reject_unrecognized_labels(tmp_path):
    (tmp_path / "progress-A.jsonl").write_text(json.dumps({"kind": "window", "name": "correction",
                                                        "proof": {"private": "not returned"}}))
    assert review.recorded_progress(tmp_path, "A") == [{"kind": "window", "name": "correction"}]
    (tmp_path / "metrics-A.jsonl").write_text(json.dumps({"event": "finish", "name": "unknown",
                                                        "status": "complete"}))
    with pytest.raises(ValueError):
        review.recorded_metrics(tmp_path, "A")
    (tmp_path / "progress-A.jsonl").write_text(json.dumps({"kind": "stage", "name": "unknown"}))
    with pytest.raises(ValueError):
        review.recorded_progress(tmp_path, "A")


def test_campaign_path_cannot_escape_allowlist():
    for campaign in ("../voice-memory5-A", "voice-memory5-A/../A", "voice-memory5-X"):
        with pytest.raises(ValueError):
            review.review(campaign)
