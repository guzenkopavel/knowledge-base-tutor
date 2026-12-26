"""Intent previews show the actual first probe and time available before the deadline."""

from scripts.learning_lab import programs
from services.courses.learning.intents import _first_probe, schedule


def test_schedule_clips_and_deduplicates_windows():
    manifest = programs.mastery_programs()["mobile-appsec"]
    data = {"origin": {"kind": "request"}, "windows": [
        {"start": "2027-01-01T10:00:00Z", "minutes": 30},
        {"start": "2027-01-02T10:00:00Z", "minutes": 30},
    ], "deadline": "2027-01-03T00:00:00Z"}
    timing = schedule(data, manifest)
    assert (timing["requiredMinutes"], timing["availableMinutes"], timing["missingMinutes"]) == (81, 60, 21)
    assert timing["options"]
    data["windows"][1]["start"] = "2027-01-01T10:15:00Z"
    assert schedule(data, manifest)["availableMinutes"] == 45
    data["deadline"] = "2027-01-01T10:25:00Z"
    assert schedule(data, manifest)["availableMinutes"] == 25
    data["windows"] = [{"start": "not a date", "minutes": 30}]
    assert schedule(data, manifest) is None


def test_probes_are_scoped_to_each_goal():
    manifest = programs.mastery_programs()["mobile-appsec"]
    probes = [_first_probe(manifest, goal) for goal in manifest["goals"].values()]
    assert len(set(probes)) == len(manifest["goals"])
    for probe, goal in zip(probes, manifest["goals"].values(), strict=True):
        for criterion in manifest["criteria"]:
            action = manifest["criteria"][criterion]["action"].rstrip(" .;")
            if criterion not in goal["criteria"]:
                assert action not in probe
