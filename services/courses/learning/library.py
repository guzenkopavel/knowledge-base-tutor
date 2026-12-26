"""Only the server talks to Library. Never cache a positive decision across requests."""

from collections import defaultdict

from services.knowledge_library.auth import Failure as LibraryFailure
from services.knowledge_library.client import Client

from ..contracts import Failure
from ..storage import digest


def request_for(placement):
    return {
        **{k: placement[k] for k in ("format", "role", "purpose")},
        "ref": placement["resource"],
    }


def matches(entry, placement):
    if entry["status"] != "available":
        return False
    item = entry["item"]
    if (
        item["language"] != placement["language"]
        or item["format"] != placement["format"]
    ):
        return False
    return any(
        r["decision"]["state"] == "approved"
        and r["link"]["role"] == placement["role"]
        and r["link"]["from"] == placement["resource"]
        and r["link"]["to"] == placement["knowledge"]
        for r in entry["relations"]
    )


class Library:
    def __init__(self, client: Client, reviewed, *, subscription=None):
        self.client = client
        self.reviewed = reviewed
        self.subscription = subscription

    def inspect(self, placements):
        result = {}
        groups = defaultdict(list)
        for pid, p in placements.items():
            group = (
                (None, None, None)
                if self.subscription
                else (p["role"], p["format"], p["purpose"])
            )
            groups[group].append((pid, p))
        try:
            for (role, fmt, purpose), items in groups.items():
                for i in range(0, len(items), 100):
                    page = items[i : i + 100]
                    if self.subscription:
                        reply = self.client.call(
                            "snapshot",
                            {"items": [request_for(p) for _, p in page]},
                            id=self.subscription,
                        )
                    else:
                        reply = self.client.call(
                            "resolve",
                            {
                                "refs": [p["resource"] for _, p in page],
                                "role": role,
                                "format": fmt,
                                "purpose": purpose,
                            },
                        )
                    for (pid, p), entry in zip(page, reply["items"], strict=True):
                        result[pid] = matches(entry, p)
        except LibraryFailure as exc:
            raise Failure(503, "dependency_unavailable") from exc
        return result

    def review(self, manifest):
        approved = self.reviewed(manifest)
        current = self.inspect(manifest["placements"])
        return {k: v for k, v in approved.items() if current.get(k)}

    def request(self, placement, *, key):
        # A stable key represents an author request, not a shared producer job.
        return self.client.call("enrich", placement, key=key)

    def read(self, placement, offset=0):
        if not self.inspect({"active": placement})["active"]:
            raise Failure()
        try:
            return self.client.call(
                "read", {**request_for(placement), "offset": offset}
            )
        except LibraryFailure as exc:
            if exc.status in {401, 403, 404}:
                raise Failure() from None
            raise Failure(503, "dependency_unavailable") from exc


def request_missing(port, request):
    return port.request(request, key=digest(["preparation.v1", request]))
