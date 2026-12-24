"""Read-only projection check for the synthetic Persea A1 path at revision 44.

Usage: python3 persea-a1-portability.py ~/.local/share/persea-deeptutor/study/path.txt
No import into another LMS, no network writes, no learner text in output.
"""

import http.client
import json
import re
import sys
from collections import Counter
from pathlib import Path


def project(data):
    expected = {
        "Make a polite request for an item": "request",
        "Understand and specify how many towels": "quantity",
    }
    # For this fixed fixture only. Production bindings must be saved at publication.
    mapping = {
        point["id"]: expected[point["name"]]
        for module in data["modules"]
        for point in module["knowledge_points"]
    }
    assert data["version"] == 44 and sorted(mapping.values()) == sorted(
        expected.values()
    )
    rows = data["quiz_attempts"]
    assert len({row["question_id"] for row in rows}) == len(rows) == 10
    assert not data["pending_question"]
    return {
        "attempts": [
            {
                "ordinal": i,
                "goal": mapping[row["knowledge_point_id"]],
                "result": "void"
                if row["voided"]
                else "correct"
                if row["is_correct"]
                else "incorrect",
                "at": row["timestamp"],
            }
            for i, row in enumerate(rows, 1)
        ],
        "reviews": [
            {"goal": mapping[item["knowledge_point_id"]], "due": item["due_at"]}
            for item in data["review_queue"]
        ],
    }


def check():
    key = Path(sys.argv[1]).read_text().strip()
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", key):
        raise ValueError("Invalid local path identifier")
    api = http.client.HTTPConnection("127.0.0.1", 18081, timeout=5)
    try:
        api.request("GET", "/api/mastery-paths/progress/" + key)
        response = api.getresponse()
        assert response.status == 200
        data = json.load(response)
    finally:
        api.close()
    portable = json.dumps(project(data))
    assert key not in portable
    snapshot = json.loads(portable)
    foreign_keys = {"request": "B-7", "quantity": "B-2"}
    for ids in (foreign_keys, {"request": "C-2", "quantity": "C-7"}):
        attempts = {}
        for event in snapshot["attempts"] * 2:
            attempts[event["ordinal"]] = (ids[event["goal"]], event["result"])
        counts = Counter(result for _, result in attempts.values())
        assert counts == {"correct": 8, "incorrect": 1, "void": 1}
        assert sorted(
            ids[r["goal"]] for r in snapshot["reviews"] if r["due"]
        ) == sorted(ids.values())
    print(
        "Two synthetic mappings, replay x2:",
        counts,
        "reviews:",
        len(snapshot["reviews"]),
    )
    print(
        "Native stage:",
        data["current_stage"],
        "first voided item's native help flag:",
        data["quiz_attempts"][0]["assistance_used"],
    )


if __name__ == "__main__":
    check()
