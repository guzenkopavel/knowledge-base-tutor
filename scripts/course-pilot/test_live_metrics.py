from live_metrics import continuity, intervals, quantiles, report


def row():
    return {
        "version": "candidate",
        "kind": "feedback",
        "engine": "deeptutor",
        "mode": "review",
        "marks": {
            "speechEnd": 0,
            "review": 750,
            "submit": 1700,
            "receipt": 1800,
            "verdict": 2500,
            "sound": 2600,
            "content": 2800,
            "end": 3300,
        },
        "outcome": "ok",
        "gaps": [],
    }


def test_ranks_and_boundaries():
    assert quantiles(range(1, 41)) == {"n": 40, "p50": 20.5, "p95": 38}
    assert quantiles([]) is None
    assert intervals(row())["C2"] == 300
    assert intervals(row())["editing"] == 950
    assert intervals(dict(row(), mode="auto"))["C1"] == 1800
    assert not intervals(dict(row(), marks={"speechEnd": None}))


def test_cancelled_cannot_improve_latency():
    result = report([row()] * 29 + [dict(row(), outcome="cancelled")])
    assert not result["groups"]["candidate/deeptutor/review"]["ms"]["C2"]["passes"]
    assert result["C6"]["candidate/feedback"]["rate"] is None


def test_gaps_and_strict_limit():
    rows = [dict(row(), gaps=[250])] * 38 + [dict(row(), gaps=[251, 252])] * 2
    assert continuity(rows)["gapCount"] == 4
    assert continuity(rows)["rate"] == 0.05
    assert not continuity(rows)["passes"]
    assert continuity(rows + [row()])["passes"]


def test_paired_deeptutor():
    base = dict(row(), version="base", marks={"receipt": 100, "verdict": 1100})

    def passed(n):
        return report([base] * n + [row()] * 30)["groups"][
            "candidate/deeptutor/review"
        ]["ms"]["C3"]["passes"]

    assert passed(30)
    assert not passed(29)


def test_stop_lead_requires_verified_output():
    sample = dict(
        row(),
        phase="middle",
        marks={"interruptStart": 300, "stopped": 430, "detected": 650},
    )
    assert intervals(sample) == {
        "C5": 0,
        "endToStop": 130,
        "detection": 350,
        "signedStopDelta": -220,
    }
    del sample["marks"]["stopped"]
    assert "C5" not in intervals(sample)
