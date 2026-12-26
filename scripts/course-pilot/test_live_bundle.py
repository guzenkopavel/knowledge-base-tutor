import pytest
import latency_compare as compare


def test_bundle_preserves_distinct_complete_configurations():
    keys={"MEMORY_ENGINE_WAKEUP","MEMORY_COURSE_COLD_BANK_WAIT","COURSES_ASSESSMENT_EARLY_DISPATCH"}
    assert compare.bundle_flags("A")==dict.fromkeys(keys,"0")
    assert compare.bundle_flags("D")==dict.fromkeys(keys,"1")
    plan=compare.bundle_experiment()
    assert plan["arms"]=={"A":compare.bundle_flags("A"),"D":compare.bundle_flags("D")}
    assert plan["singleFlagAttribution"] is False
    assert plan["assessmentEarlyDispatch"]=="not_directly_measured"
    with pytest.raises(ValueError):
        compare.bundle_flags("B")


def test_bundle_plan_covers_exactly_twelve_slots():
    from uuid import uuid4
    rows=compare.slots(str(uuid4()))
    assert len(rows)==12 and len({r["subject"] for r in rows})==12
    assert {(r["arm"],r["kind"],r["profile"]) for r in rows}=={
        (a,k,v) for a in "AD" for k in ("personal","role") for v in "GFX"}
    assert compare.EXTRA=={"G":4,"F":4,"X":4,"memory":192,"tutor":48,"grader":0}
