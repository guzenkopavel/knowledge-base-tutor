"""Protocol tests with isolated persistence. Database tests exercise actual grants."""

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import httpx
import pytest
from fastapi.testclient import TestClient

from services.knowledge_library import http, wire
from services.knowledge_library.auth import Actor, Failure
from services.knowledge_library.client import Client

HEADERS = {
    "Authorization": "Bearer product",
    "X-Tenant-Id": "lab",
    "X-Subject-Id": "student",
}
EXAMPLES = json.loads(
    (
        Path(__file__).resolve().parents[3]
        / "packages/knowledge-contracts/examples.json"
    ).read_text()
)["valid"]


def sample(name):
    return next(i["value"] for i in EXAMPLES if i["schema"] == name)


@pytest.fixture
def api(monkeypatch):
    db = MagicMock()
    db.__enter__.return_value = db
    monkeypatch.setenv("KNOWLEDGE_LIBRARY_DSN", "disposable")
    monkeypatch.setattr(http.psycopg, "connect", Mock(return_value=db))
    dispatch = Mock()
    monkeypatch.setitem(
        sys.modules,
        "services.knowledge_library.repository",
        SimpleNamespace(dispatch=dispatch),
    )

    def authorize(*permissions, subject=True):
        identity = ("p", "server", permissions, ["lab"], 1, {})
        db.execute.side_effect = [
            Mock(fetchone=lambda: identity),
            Mock(fetchone=lambda: (permissions,)),
            Mock(fetchall=lambda: [("lab",)] if subject else []),
        ]

    with TestClient(http.create_app()) as client:
        yield client, db, dispatch, authorize


def test_contract_routes(api):
    client, db, dispatch, authorize = api
    assert client.get("/openapi.json").json() == wire.API
    for op, (method, path, spec) in wire.ROUTES.items():
        authorize(spec["x-permission"], "knowledge.budget")
        body = sample(wire._name(spec["requestBody"])) if method == "post" else None
        result = sample(wire._name(spec["responses"]["200"]))
        if op == "read":
            result = next(
                i["value"] for i in EXAMPLES if i["value"].get("kind") == "chunk"
            )
        dispatch.return_value = result
        params = {}
        if "{id}" in path:
            params["id"] = "op1"
            path = path.format(id="op1")
        if op == "events":
            params["after"] = 7
            path += "?after=7"
        headers = dict(HEADERS)
        if any(p["$ref"].endswith("/Key") for p in spec["parameters"]):
            headers["Idempotency-Key"] = "once"
        response = client.request(method, path, json=body, headers=headers)
        assert response.status_code == 200, (op, response.text)
        assert response.headers["Cache-Control"] == "no-store"
        assert response.json() == result
        actor = Actor(
            "p",
            "lab",
            "student",
            "server",
            frozenset([spec["x-permission"], "knowledge.budget"]),
        )
        dispatch.assert_called_with(
            db, actor, op, body or {}, params, headers.get("Idempotency-Key", "")
        )


def test_scope_and_permissions(api):
    client, db, dispatch, authorize = api
    read = sample("Read")
    for replacement, status in [
        ({"Authorization": "Basic invalid"}, 401),
        ({"X-Tenant-Id": "other"}, 403),
        ({"X-Subject-Id": "other"}, 403),
    ]:
        authorize("knowledge.read", subject=False)
        assert (
            client.post(
                "/v1/read", headers={**HEADERS, **replacement}, json=read
            ).status_code
            == status
        )
    authorize("knowledge.status")
    assert client.post("/v1/read", headers=HEADERS, json=read).status_code == 403
    authorize("knowledge.read")
    db.execute.side_effect = [
        Mock(fetchone=lambda: ("p", "server", ["knowledge.read"], ["lab"], 1, {})),
        Mock(fetchone=lambda: None),
    ]
    assert client.post("/v1/read", headers=HEADERS, json=read).status_code == 403
    for path, body, permission in [
        ("/v1/read", {**read, "purpose": "evaluate"}, "knowledge.read"),
        (
            "/v1/subscriptions/p/snapshot",
            {"items": [{**sample("SnapshotQuery")["items"][0], "purpose": "evaluate"}]},
            "knowledge.subscribe",
        ),
    ]:
        authorize(permission)
        assert client.post(path, headers=HEADERS, json=body).status_code == 403
    dispatch.assert_not_called()


def test_no_repository_call_for_invalid_wire_data(api):
    client, db, _, _ = api
    for bad in [b'{"a":1,"a":2}', b"null", b'{"input":NaN}', b'{"query":"\\u0000"}']:
        response = client.post(
            "/v1/read",
            headers={**HEADERS, "Content-Type": "application/json"},
            content=bad,
        )
        assert response.status_code == 422
        assert response.json() == {"code": "invalid_request"}
    for query in ("", "?after=-1", "?after=1&after=2", "?after=2&appId=Q"):
        assert (
            client.get(
                "/v1/subscriptions/p/events" + query, headers=HEADERS
            ).status_code
            == 422
        )
    assert (
        client.post("/v1/imports", headers=HEADERS, json=sample("Import")).status_code
        == 422
    )
    assert (
        client.post(
            "/v1/read",
            headers=[*HEADERS.items(), ("X-Tenant-Id", "other")],
            json=sample("Read"),
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/v1/read", headers=HEADERS, json={**sample("Read"), "appId": "Q"}
        ).status_code
        == 422
    )
    db.__enter__.assert_not_called()


def test_unexpected_grader_output_rolls_back(api):
    client, db, dispatch, authorize = api
    read = sample("Read")
    authorize("knowledge.read")
    dispatch.return_value = {"kind": "evaluation", "key": "private", "ref": read["ref"]}
    response = client.post("/v1/read", headers=HEADERS, json=read)
    assert response.status_code == 503
    assert response.json() == {"code": "unavailable"}
    assert db.__exit__.call_args.args[0] is Failure
    authorize("knowledge.read", "knowledge.evaluate")
    response = client.post(
        "/v1/read", headers=HEADERS, json={**read, "purpose": "evaluate"}
    )
    assert response.json() == dispatch.return_value


def test_client_no_blind_retries():
    calls = []

    def respond(request):
        calls.append(request)
        if len(calls) == 1:
            raise httpx.ReadTimeout("lost response")
        if len(calls) == 2:
            return httpx.Response(409, json={"code": "key_reused"})
        if len(calls) == 3:
            return httpx.Response(200, json={**sample("Receipt"), "hidden": "private"})
        return httpx.Response(200, json=sample("Receipt"))

    with Client(
        "http://localhost",
        "product",
        "lab",
        "student",
        transport=httpx.MockTransport(respond),
    ) as client:
        for n, code in enumerate(("unavailable", "key_reused", "unavailable"), 1):
            with pytest.raises(Failure, match=code):
                client.call("importRevision", sample("Import"), key="once")
            assert len(calls) == n
        assert client.call("operation", id="op1") == sample("Receipt")
    assert calls[-1].url.path == "/v1/operations/op1"
    assert calls[0].headers["Idempotency-Key"] == "once"
    assert all(calls[0].headers[k] == v for k, v in HEADERS.items())
