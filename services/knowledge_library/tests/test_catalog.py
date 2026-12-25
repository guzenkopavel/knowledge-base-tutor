"""Revision invariants at the HTTP boundary."""

from concurrent.futures import ThreadPoolExecutor

import pytest

from .test_isolation import RIGHTS, USE, denied, resource, scope, write


def test_versions_and_license(clients):
    p = clients["P"]
    cid = scope(clients, "shared")
    source = resource(cid)

    def ingest(doc):
        return write(p, "importRevision", doc)["ref"]

    with ThreadPoolExecutor(2) as pool:
        a, b = pool.map(ingest, [source, source])
    assert a == b
    denied(ingest, {**source, "title": "other"}, status=409)
    updated = {**source, "revision": 2, "asset": {**source["asset"], "text": "N"}}
    current = ingest(updated)
    assert ingest(source) == a
    assert p.call("read", {**USE, "ref": current})["text"] == "N"
    assert p.call("read", {**USE, "ref": a})["text"] == "Движение"
    restricted = {**source, "rights": [r for r in RIGHTS if r != "display"]}
    assert ingest(restricted) == a
    denied(p.call, "read", {**USE, "ref": a})
    assert p.call("read", {**USE, "ref": current})["text"] == "N"


def test_fragments(clients):
    p = clients["P"]
    cid = scope(clients, "shared")
    part = {
        "fragmentId": "a",
        "classification": "open",
        "locator": {"unit": "char", "start": 1, "end": 4},
    }
    doc = {**resource(cid), "fragments": [part]}
    ref = write(p, "importRevision", doc)["ref"]
    assert p.call("read", {**USE, "ref": {**ref, "fragmentId": "a"}})["text"] == "виж"
    for invalid in (
        [part, part],
        [{**part, "locator": {"unit": "char", "start": 3, "end": 100}}],
        [{**part, "locator": {"unit": "ms", "start": 1, "end": 2}}],
    ):
        denied(
            write,
            p,
            "importRevision",
            {**doc, "fragments": invalid, "revision": 2},
            status=422,
        )
    denied(p.call, "read", {**USE, "ref": {**ref, "fragmentId": "other"}})


def test_link_without_copy(clients):
    p = clients["P"]
    cid = scope(clients, "shared", ["link", "discover", "import"])
    doc = {
        **resource(cid),
        "format": "link",
        "rights": ["link", "discover"],
        "asset": {"kind": "link", "url": "https://example.org/resource"},
    }
    ref = write(p, "importRevision", doc)["ref"]
    assert (
        p.call("read", {**USE, "purpose": "link", "format": "link", "ref": ref})["url"]
        == doc["asset"]["url"]
    )
    denied(p.call, "read", {**USE, "format": "link", "ref": ref})
    denied(
        write,
        p,
        "importRevision",
        {**resource(cid), "rights": ["store","display"], "objectId": "copy"},
        status=403,
    )


@pytest.mark.parametrize("order", [(1, 2), (2, 1)])
def test_alias_search_and_pagination(clients, order):
    p = clients["P"]
    cid = scope(clients, "tenant")
    for i in order:
        doc = {
            "kind": "concept",
            "language": "ru",
            "objectId": "c" + str(i),
            "revision": 1,
            "collectionId": cid,
            "rights": RIGHTS,
            "title": "Движение",
            "aliases": ["motion"],
        }
        write(p, "importRevision", doc)
    query = {**USE, "query": "motion", "limit": 1, "collectionId": cid}
    page = p.call("search", query)
    assert page["total"] == 2
    assert page["items"][0]["ref"]["objectId"] == "c1"
    assert (
        p.call("search", {**query, "cursor": page["cursor"]})["items"][0]["ref"][
            "objectId"
        ]
        == "c2"
    )
