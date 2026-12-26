import hashlib

from scripts.learning_lab import dt4_programs as dt4
from scripts.learning_lab import programs
from services.courses.learning import publication


class Local:
    review = staticmethod(dt4.supports)


def test_pilot_preserves_independent_variants():
    editions = dt4.editions()
    for manifest in editions:
        assert not any(p["resource"]["objectId"].startswith("tool-")
                       for p in manifest["placements"].values())
        result = publication.prepare(manifest, Local(), families=dt4.families(),
                                     capabilities=manifest["requiredCapabilities"])
        assert result.ready, result.gaps
    intro = [m for m in editions if m["course"] == "physics-intro"]
    assert {m["steps"]["probe"]["variant"]["id"] for m in intro} == {"F2-ruler", "F4-ruler"}
    assert programs.mastery_programs(seen={"F2"})["physics-intro"]["steps"]["probe"]["variant"]["id"] == "F4-ruler"


def test_research_sources_are_pinned_and_separate():
    sources = dt4.sources()
    assert set(sources) == {"F2", "F4", "G6", "G9"}
    docs = {d["objectId"]: d for d in dt4.extra_docs()}
    for key, data in sources.items():
        text = docs["tool-" + key]["asset"]["text"]
        assert text == dt4.source_text(data)
        assert hashlib.sha256(text.encode()).hexdigest()
    for manifest in dt4.research_editions():
        assert manifest["edition"].endswith("-dt4-research")
        result = publication.prepare(manifest, Local(), families=dt4.families(),
                                     capabilities=manifest["requiredCapabilities"])
        assert result.ready, result.gaps
        for step in manifest["steps"].values():
            if step["method"]["id"] == "M6" and manifest["course"].startswith("physics"):
                assert step["variant"]["id"].startswith("dt4-")
