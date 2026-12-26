import pytest

import tail as t
from episode_close import candidate, review_sha
from test_tail import fixture as fixture


def test_candidate_matches_review(fixture):
    _, _, ep, review, _, snap = fixture
    shutdown = review.with_name("review.shutdown.json")
    result = candidate(ep, shutdown, snap)
    assert result == t.c.read(review)
    assert review_sha(result) == t.c.sha(review)


def test_refuse_mismatched_snapshot_and_shutdown(fixture):
    _, _, ep, review, _, snap = fixture
    shutdown = review.with_name("review.shutdown.json")
    with pytest.raises(ValueError, match="not the current"):
        candidate(ep, shutdown, dict(snap, last=1))
    wrong = dict(snap, counts=dict(snap["counts"], memory=snap["counts"]["memory"] - 1))
    with pytest.raises(ValueError, match="not the current"):
        candidate(ep, shutdown, wrong)
    data = t.c.read(shutdown)
    data["boundarySha"] = "0" * 64
    shutdown.write_text(__import__("json").dumps(data))
    with pytest.raises(ValueError, match="shutdown evidence changed"):
        candidate(ep, shutdown, snap)
