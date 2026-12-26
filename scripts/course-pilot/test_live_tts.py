from collections import Counter

import pytest
from tts_series import economics, manifest, report

RUN = "164050f4-5ce7-4e65-8041-d018f125f299"


def test_design():
    m = manifest(RUN)
    assert m == manifest(RUN)
    assert len(m["corpus"]) == 12 and "two towel," in m["corpus"]["06"]
    assert Counter(r["series"] for r in m["slots"]) == {
        "warm": 16,
        "primary": 576,
        "speech": 120,
        "button": 24,
    }
    categories = Counter(
        (r["cell"], r["profile"], r["index"] % 2, r["case"])
        for r in m["slots"]
        if "case" in r
    )
    assert len(categories) == 48 and set(categories.values()) == {6}
    assert len(manifest(RUN, ["auto"])["slots"]) == len(m["slots"]) + 144
    with pytest.raises(ValueError):
        manifest(RUN, ["auto", "auto"])


def test_unknown_incomplete_and_paired():
    plan = manifest(RUN)["slots"]
    results = []
    for row in plan:
        if (
            row["cell"] != "personal"
            or row["series"] != "primary"
            or row["profile"] not in "GL"
        ):
            continue
        i = row["index"]
        if i > 32:
            continue
        marks = {
            "submit": 10,
            "content": 110 + (row["profile"] == "G"),
            "sound": 90,
            "end": 420,
        }
        if i == 32:
            del marks["end"]
        results.append(
            {
                "slot": row["slot"],
                "marks": marks,
                "verified": True,
                "gaps": [],
                "scope": "personal",
                "outcome": "ok",
                "answer": {30: "Hi!", 31: "violin"}.get(
                    i, "viola" if i % 2 else "guitar"
                ),
            }
        )
    stats = report(plan, results)["G/primary/personal"]
    assert stats["outcomes"] == {"ok": 29, "wrong": 2, "unknown": 1, "not_started": 4}
    assert stats["C4"]["passes"] is None and stats["C4"]["paired"]["p95"] == 1
    assert not stats["C6"]["passes"]
    with pytest.raises(ValueError):
        report(plan, results + results[:1])


def test_economics():
    assert economics(None, None, 0, 0, 0, 0, None)["ttsHour"] is None
    assert economics(1, 2, 0, 0, 0, 1, 0)["ttsMinute"] is None
    result = economics(0.5, 1, 60, 1800, 2, 8, 0.01)
    assert result["monthly"][10000] == {"tts": 10000, "other": 20000}
    assert result["ttsAnswer"] == 0.25


def test_listener_order_and_no_partial_disclosure(tmp_path):
    import json

    from tts_blind import DIMS, prepare
    from tts_review import review

    rows = [
        dict(slot=str(i) + p, row=f"{i:02}", code=p, status="ok", **{"pass": 1})
        for i in range(1, 7)
        for p in "LGXF"
    ]
    (tmp_path / "index.jsonl").write_text("\n".join(map(json.dumps, rows)))
    prepare(tmp_path).close()
    db = prepare(tmp_path)
    assert db.execute(
        "SELECT listener,count(*),sum(first) FROM trial GROUP BY listener"
    ).fetchall() == [(1, 24, 6), (2, 24, 6)]
    for listener in (1, 2):
        grade = {d: listener + 2 for d in DIMS}
        grade.update(language="EN", heard="fixture", defects=[])
        db.execute(
            "UPDATE trial SET score=? WHERE listener=?", (json.dumps(grade), listener)
        )
        db.commit()
        result = review(tmp_path)
        if listener == 1:
            assert result == {"available": 24, "completed": [24, 0]}
    from tts_blind import comparison, dimensions, validate_check

    assert "ratings" not in result and result["required"] == [6, 6]
    for listener in (1, 2):
        while group := comparison(db, listener):
            gid, number, raw = group
            codes = json.loads(raw)
            assert len(set(codes)) == 4
            assert not comparison(db, 3)
            item = {
                "preferred": "tie",
                "versions": {
                    c: dict(
                        accuracy="exact",
                        defects=[],
                        **{k: 4 for k in dimensions(number)},
                    )
                    for c in codes
                },
            }
            validate_check(item, codes, number)
            with pytest.raises(ValueError):
                validate_check(dict(item, preferred="external"), codes, number)
            with pytest.raises(ValueError):
                validate_check(dict(item, versions={}), codes, number)
            db.execute(
                "UPDATE comparison SET rating=? WHERE id=?", (json.dumps(item), gid)
            )
        db.commit()
        result = review(tmp_path)
        if listener == 1:
            assert result["comparisons"] == [6, 0] and "votes" not in result
    assert result["votes"] == {"tie": 12}
    assert result["comparisonRatings"]["G"]["transition"] == {4: 2}
    assert result["ratings"]["G/RU"]["clarity"]["median"] == 3.5
    assert len(result["check"]) == 24 and result["check"][0]["disagreement"] == DIMS

    def count_scores(field):
        return sum(
            sum(g["clarity"]["distribution"].values()) for g in result[field].values()
        )

    assert count_scores("firstRatings") == 12
    assert count_scores("repeatRatings") == 36
    db.execute("DELETE FROM comparison WHERE listener=1 AND row_num='03'")
    db.commit()
    hidden = review(tmp_path)
    assert hidden["incomplete"] and "votes" not in hidden and "check" not in hidden
    db.close()

    # Expand the initial block as the real second invocation would do.
    rows.extend(
        {
            "slot": f"{take}-{i}-{p}",
            "row": f"{i:02}",
            "code": p,
            "pass": take,
            "status": "ok",
        }
        for take in (1, 2)
        for i in range(1 if take == 2 else 7, 13)
        for p in "LGXF"
    )
    (tmp_path / "index.jsonl").write_text("\n".join(map(json.dumps, rows)))
    db = prepare(tmp_path)
    assert db.execute(
        "SELECT listener,count(*),sum(first),count(score) FROM trial GROUP BY listener"
    ).fetchall() == [(1, 96, 12, 24), (2, 96, 12, 24)]
    assert db.execute("SELECT count(*) FROM comparison").fetchone() == (48,)
    assert review(tmp_path) == {"available": 96, "completed": [24, 24]}
    db.close()


def test_started_loss_and_drift(tmp_path):
    import json

    from tts_series import collect
    from tts_trial import observation

    plan = manifest(RUN)
    row = next(r for r in plan["slots"] if r["series"] == "primary")
    (tmp_path / "series.json").write_text(json.dumps(plan))
    dest = tmp_path / "trials"
    dest.mkdir()
    start = dest / (row["slot"] + ".start")
    start.touch()
    key = row["profile"] + "/primary/" + row["cell"]
    assert collect(tmp_path)[key]["outcomes"] == {"unknown": 1, "not_started": 35}
    data = observation(row, {"outcome": "error", "marks": {"sound": 0}})
    start.with_suffix(".json").write_text(json.dumps(data))
    assert collect(tmp_path)[key]["outcomes"]["interrupted"] == 1
    plan["checksums"] = {}
    (tmp_path / "series.json").write_text(json.dumps(plan))
    with pytest.raises(ValueError):
        collect(tmp_path)


def test_reject_wrong_lesson_and_missing_output_clock():
    from tts_trial import matches_trial

    for row in manifest(RUN)["slots"]:
        if row["series"] == "warm":
            continue
        result = {k: row[k] for k in ("kind", "mode", "scenario", "engine", "run")}
        result.update(
            version="candidate",
            phase=row.get("phase", ""),
            binding={"profile": row["profile"], "slot": row["slot"]},
        )
        assert not matches_trial(row, dict(result, binding=None))
        assert matches_trial(row, result)
        for field in ("mode", "phase", "scenario", "engine", "kind", "run", "version"):
            assert not matches_trial(row, dict(result, **{field: "wrong"}))

    slots = [
        r
        for r in manifest(RUN)["slots"]
        if r["series"] == "button" and r["profile"] == "L"
    ]
    results = [
        {
            "slot": r["slot"],
            "outcome": "ok",
            "verified": True,
            "marks": {"interruptStart": 10, "detected": 10, "stopCall": 10.2},
        }
        for r in slots
    ]
    assert report(slots, results)["L/button/all"]["outcomes"] == {"unknown": 6}
    results[0]["marks"]["stopped"] = 32
    stats = report(slots, results)["L/button/all"]
    assert stats["outcomes"] == {"unknown": 5, "ok": 1}
    assert stats["C5"]["p50"] == 22 and "passes" not in stats["C5"]


def test_pcm_signal_edges():
    import struct

    from tts_signal import signal

    raw = bytes(480) + struct.pack("<hh", -32768, 32767) * 120 + bytes(240)
    assert signal(raw, 600) == {
        "duration_ms": 25,
        "leading_ms": 10,
        "trailing_ms": 5,
        "rail_samples": 240,
    }
    with pytest.raises(ValueError):
        signal(raw, 599)
    with pytest.raises(ValueError):
        signal(bytes(480), 240)


def test_pcm_unpaired(tmp_path):
    import json

    from tts_signal import compare

    item = {"row": "01", "code": "L", "slot": RUN, "status": "ok", "samples": 240}
    item["pass"] = 1
    (tmp_path / (RUN + ".pcm")).write_bytes(b"\x00\x20" * 240)
    (tmp_path / "index.jsonl").write_text(json.dumps(item))
    with pytest.raises(ValueError, match="Unpaired"):
        compare(tmp_path)


def test_blind_expansion_prioritizes_unheard_texts_without_reassigning_votes(tmp_path):
    import json

    from tts_blind import prepare

    rows = [
        {"slot": f"{n}-{p}", "row": f"{n:02}", "code": p, "pass": 1, "status": "ok"}
        for n in range(1, 13)
        for p in "LGXF"
    ]
    index = tmp_path / "index.jsonl"
    index.write_text("\n".join(map(json.dumps, rows[:24])))
    db = prepare(tmp_path)
    db.execute("UPDATE trial SET score='saved' WHERE listener=2 AND position<3")
    db.commit()

    def aliases(db):
        return set(db.execute("SELECT listener,code,slot,score FROM trial"))

    initial = aliases(db)
    db.close()
    index.write_text("\n".join(map(json.dumps, rows)))
    db = prepare(tmp_path)
    assert initial <= aliases(db)
    query = "SELECT listener,position,first,score,code FROM trial ORDER BY listener,position"
    order = db.execute(query).fetchall()
    for listener, pos, first, score, _ in order:
        assert first == (pos < 12)
        assert score == ("saved" if listener == 2 and pos < 3 else None)
    db.close()
    db = prepare(tmp_path)
    assert db.execute(query).fetchall() == order
    db.close()
