"""Library v1 protocol shared by the server and the product-side HTTP adapter."""

import json
from functools import lru_cache
from pathlib import Path

from jsonschema import Draft202012Validator

from .auth import Failure

API = json.loads(
    (
        Path(__file__).resolve().parents[2]
        / "packages/knowledge-contracts/openapi.json"
    ).read_text()
)
ROUTES = {
    spec["operationId"]: (method, path, spec)
    for path, methods in API["paths"].items()
    for method, spec in methods.items()
}
ERRORS = {
    401: {"unauthenticated"},
    403: {"forbidden"},
    404: {"not_found"},
    409: {"key_reused", "stale_version", "cursor_expired"},
    422: {"unsupported", "invalid_request"},
    503: {"unavailable"},
}


def invalid():
    raise Failure(422, "invalid_request")


def unavailable():
    raise Failure(503, "unavailable")


def _object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate property")
    # PostgreSQL JSONB rejects NULs and unpaired surrogates even when escaped.
    for value in (*result.keys(), *result.values()):
        _check_text(value)
    return result


def _check_text(value):
    if isinstance(value, str):
        if "\x00" in value:
            raise ValueError("invalid text")
        value.encode()
    elif isinstance(value, list):
        for item in value:
            _check_text(item)


def _reject_number(_):
    # This version of the protocol has only integers, including monetary amounts.
    raise ValueError("integer required")


def decode(raw):
    data = json.loads(
        raw.decode("utf8"),
        object_pairs_hook=_object,
        parse_float=_reject_number,
        parse_constant=_reject_number,
    )
    if not isinstance(data, dict):
        raise TypeError("expected an object")
    return data


def _name(body):
    return body["content"]["application/json"]["schema"]["$ref"].split("/")[-1]


@lru_cache
def validator(name):
    return Draft202012Validator(
        {"components": API["components"], "$ref": "#/components/schemas/" + name},
        format_checker=Draft202012Validator.FORMAT_CHECKER,
    )


def check_input(operation, body, tenant, subject, key, params):
    if operation not in ROUTES:
        invalid()
    spec = ROUTES[operation][2]
    headers = {"X-Tenant-Id": tenant}
    if subject:
        headers["X-Subject-Id"] = subject
    if key:
        headers["Idempotency-Key"] = key
    values = {"header": headers, "path": dict(params), "query": {}}
    if "after" in params:
        values["query"]["after"] = values["path"].pop("after")
    for ref in spec["parameters"]:
        param = API["components"]["parameters"][ref["$ref"].split("/")[-1]]
        source = values[param["in"]]
        if not param["required"] and param["name"] not in source:
            continue
        value = source.pop(param["name"], None)
        schema = param["schema"]
        if "$ref" in schema:
            if not validator("Id").is_valid(value) or "\n" in value:
                invalid()
        elif not Draft202012Validator(schema).is_valid(value):
            invalid()
    if any(values.values()):
        invalid()
    if "requestBody" in spec:
        if not validator(_name(spec["requestBody"])).is_valid(body):
            invalid()
    elif body is not None:
        invalid()


def check_output(operation, body, result):
    spec = ROUTES[operation][2]
    if not validator(_name(spec["responses"]["200"])).is_valid(result):
        unavailable()
    if operation == "read":
        if result["ref"] != body["ref"]:
            unavailable()
        if (result["kind"] == "evaluation") != (body["purpose"] == "evaluate"):
            unavailable()
        if (result["kind"] == "link") != (body["purpose"] == "link"):
            unavailable()
    if operation in {"resolve", "snapshot"}:
        requests = (
            body["refs"]
            if operation == "resolve"
            else [item["ref"] for item in body["items"]]
        )
        if len(requests) != len(result["items"]):
            unavailable()
        for i, item in enumerate(result["items"]):
            if item["index"] != i or (
                "item" in item and item["item"]["ref"] != requests[i]
            ):
                unavailable()
    return result
