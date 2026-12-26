import base64
from hashlib import sha256
from uuid import uuid4

import pytest

from services.knowledge_library.auth import Failure

RIGHTS = ["import", "discover", "display", "store", "derive"]
USE = {"role": "topic", "format": "text", "purpose": "display"}


def write(client, action, body, key=None):
    return client.call(action, body, key=key or uuid4().hex)


def scope(clients, visibility, rights=RIGHTS):
    cid = uuid4().hex
    p = clients["P"]
    write(
        p,
        "createCollection",
        {"collectionId": cid, "title": "Лаборатория", "visibility": visibility},
    )
    who = {"application": clients["Pid"], "tenant": "school"}
    if visibility == "personal":
        who["subject"] = "same"
    write(
        p,
        "setGrant",
        {
            "collectionId": cid,
            "recipient": who,
            "rights": rights,
            "expectedPolicyRevision": 0,
        },
    )
    return cid


def resource(cid):
    return {
        "collectionId": cid,
        "objectId": "r1",
        "revision": 1,
        "kind": "resource",
        "title": "Тележка",
        "language": "ru",
        "rights": RIGHTS,
        "format": "text",
        "fragments": [],
        "dependencies": [],
        "asset": {"kind": "inline", "text": "Движение", "representation": "original"},
    }


def denied(fn, *args, status=404, **kwargs):
    with pytest.raises(Failure) as err:
        fn(*args, **kwargs)
    assert err.value.status == status


@pytest.mark.parametrize("visibility", ["shared", "tenant", "personal"])
def test_isolation(clients, visibility):
    p, q = clients["P"], clients["Q"]
    cid = scope(clients, visibility)
    grant = {
        "collectionId": cid,
        "recipient": {"application": clients["Qid"], "tenant": "school"},
        "rights": RIGHTS,
        "expectedPolicyRevision": 1,
    }
    if visibility == "shared":
        write(p, "setGrant", grant)
    else:
        denied(write, p, "setGrant", grant, status=403)
    doc = resource(cid)
    rec = write(p, "importRevision", doc, "samekey")
    assert write(p, "importRevision", doc, "samekey") == rec
    denied(write, p, "importRevision", {**doc, "title": "other"}, "samekey", status=409)
    query = {**USE, "collectionId": cid, "query": "Тележка"}
    payload = {**USE, "ref": rec["ref"]}
    for name in ("P", "P2", "P3", "Q", "Q2", "Q3"):
        client = clients[name]
        visible = (
            name == "P"
            or (visibility != "personal" and name == "P2")
            or (visibility == "shared" and name in ("Q", "Q2"))
        )
        response = client.call("search", query)
        assert response["total"] == len(response["items"]) == int(visible)
        resolved = client.call("resolve", {**USE, "refs": [rec["ref"]]})["items"][0]
        if visible:
            assert resolved["item"] == response["items"][0]
            assert client.call("read", payload)["text"] == "Движение"
        else:
            assert resolved == {"index": 0, "status": "unavailable"}
            denied(client.call, "read", payload)
        if name != "P":
            denied(client.call, "operation", id=rec["operationId"])
    denied(clients["P4"].call, "search", query, status=403)
    if visibility == "shared":
        other = write(q, "importRevision", doc, "samekey")
        assert other["operationId"] != rec["operationId"]
        write(p, "setGrant", {**grant, "rights": [], "expectedPolicyRevision": 2})
        denied(q.call, "operation", id=other["operationId"])
        denied(write, q, "importRevision", doc, "samekey")
        assert not q.call("search", query)["total"]
        assert p.call("read", payload)["text"]
    else:
        denied(write, q, "importRevision", doc, "samekey")


def test_private_derivative_and_binary(clients):
    p = clients["P"]
    cid = scope(clients, "personal")
    raw = b"synthetic document"
    doc = {
        **resource(cid),
        "format": "document",
        "asset": {
            "kind": "file",
            "mediaType": "text/plain",
            "data": base64.b64encode(raw).decode(),
            "digest": sha256(raw).hexdigest(),
        },
    }
    ref = write(p, "importRevision", doc)["ref"]
    chunk = p.call("read", {**USE, "ref": ref, "format": "document", "limit": 5})
    assert base64.b64decode(chunk["data"]) == raw[:5]
    derivative = {**resource(cid), "objectId": "copy", "dependencies": [ref]}
    child = write(p, "importRevision", derivative)["ref"]
    denied(clients["Q"].call, "read", {**USE, "ref": child})
    denied(
        write,
        p,
        "importRevision",
        {**derivative, "collectionId": scope(clients, "shared")},
        status=403,
    )
