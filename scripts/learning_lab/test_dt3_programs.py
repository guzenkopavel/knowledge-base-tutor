from scripts.learning_lab.dt3_programs import candidate, programs, school
from scripts.learning_lab.programs import families, materials, supports
from scripts.learning_lab.test_programs import prepare
from services.courses.learning import appsec, curriculum, motion
from services.courses.learning.catalog.profiles import Ref


def test_synthetic_programmes_compile_and_keep_distinct_obligations():
    base = programs()
    for m in [*base.values(), candidate("physics-9-flex"), candidate("mobile-appsec-flex")]:
        assert prepare(m).ready
        for goal in m["goals"]:
            assert any(p["goal"] == goal and p["purpose"] == "teach"
                       and p["resource"]["objectId"].startswith("study-") for p in m["placements"].values())
    motion_base, motion_new = base["physics-9-flex"], candidate("physics-9-flex")
    assert "read" not in motion_base["goals"] and "read" in motion_new["goals"]
    assert motion_new["criteria"]["stop"]["criterion"]["revision"] == 2
    assert motion_new["steps"]["diagnostic"]["method"]["id"] == "M6"
    assert motion_new["steps"]["diagnostic"]["view"] == "graph"
    old, new = base["mobile-appsec-flex"], candidate("mobile-appsec-flex")
    assert "visibility" in old["criteria"] and "notification-visibility" in new["criteria"]
    assert new["steps"]["transfer"]["criteria"] == ["notification-visibility"]
    assert new["steps"]["transfer"]["method"]["id"] == "M6"
    pair = appsec.Pair("анна", "борис")
    assert appsec._notification("Борис не видит заголовок и текст уведомления", pair).level == "complete"
    assert appsec._notification("Борис видит текст уведомления", pair).level == "incorrect"
    assert appsec._notification("Борис не видит заголовок уведомления", pair).level == "partial"
    assert appsec._notification("Борис рядом, Анна не видит заголовок и текст уведомления.", pair).uncertain
    assert appsec._notification("Борис не видит заголовок и текст уведомления?", pair).uncertain
    assert motion.score("stop", "1 до 2 с", motion.model({"t": [0, 1, 2, 3], "x": [0, 2, 2, 5]}), 2)[0] == "complete"


def test_school_profiles_are_explicit_and_licensed():
    options = curriculum.school_options("England", "Year 9", "Science")
    assert {o["curriculum"]["id"] for o in options["options"]} == {"eng-science", "eng-school"}
    assert all(o["profile"] == Ref("science-ks3").wire() for o in options["options"])
    m = programs()["science-ks3"]
    assert m["curriculum"] == Ref("eng-science").wire()
    local = school("eng-school")
    assert local["curriculum"] == Ref("eng-school").wire()
    assert local["profile"] == m["profile"] and prepare(local).ready
    docs = {d["objectId"]: d for d in materials()}
    assert "model" in docs["study-dt3-distance"]["rights"]
    assert supports(m) and families()["dt3-distance-a"] != families()["dt3-distance-b"]
