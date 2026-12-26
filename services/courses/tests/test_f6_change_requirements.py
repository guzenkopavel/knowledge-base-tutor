"""F6 optional support and mandatory outcomes have different policy effects."""

from scripts.learning_lab.f6_changes import editions
from services.courses.learning.authoring_jobs import visuals
from services.courses.learning.intents import _requirements


def requirements(manifest):
    outline = {"objectives": [{"id": key, "required_visual_tasks": visuals(manifest, key)}
                              for key in manifest["goals"]]}
    return _requirements(manifest, outline)


def test_f6_graph_support_preserves_required_checks_and_graph_reading_does_not():
    for fixed in (False, True):
        base, graph, support = editions(fixed=fixed)
        before = requirements(base)
        assert requirements(support) == before
        after = requirements(graph)
        assert set(after) - set(before) == {"read"}
        assert after["read"]["visuals"] == ["table_graph"]
        assert after["read"]["criteria"] != before["observe"]["criteria"]
        assert all(after[key] == value for key, value in before.items())
