# /// script
# requires-python = ">=3.10"
# dependencies = ["PyYAML>=6,<7", "jsonschema[format]>=4.22,<5", "referencing>=0.35,<1"]
# ///
"""Проверяет публичные HTTP-примеры относительно локальных схем OpenAPI 3.1."""

import json
import re
import sys
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

import yaml
from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry
from referencing.jsonschema import DRAFT202012

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent))
from services.common.tests.change_paths import memory_api_change

API_DIR = memory_api_change(HERE.parent.parent)
COLLECTION = HERE / "service-api.postman_collection.json"
DOCUMENTS = {
    "agent-profile.openapi.yaml": "agentBase",
    "openapi.yaml": "memoryBase",
    "memory-profile.openapi.yaml": "memoryBase",
    "user-profile.openapi.yaml": "userBase",
}


def load_contracts():
    registry = Registry()
    operations = {}
    for filename, host in DOCUMENTS.items():
        path = API_DIR / filename
        document = yaml.safe_load(path.read_text())
        uri = path.as_uri()
        registry = registry.with_resource(uri, DRAFT202012.create_resource(document))
        for route, methods in document["paths"].items():
            if route.startswith("/internal/"):
                continue
            for method, op in methods.items():
                if method.lower() not in {"get", "put", "post", "delete", "options", "head", "patch", "trace"}:
                    continue
                key = op["operationId"]
                if key in operations:
                    raise ValueError(f"Повтор operationId {key}")
                operations[key] = (host, route, method.upper(), uri, op)
    return registry, operations


def check_example(item, contract, registry):
    host, route, method, uri, op = contract
    resolver = registry.resolver(uri)

    operation_ref = f"{uri}#/paths/{route.replace('/', '~1')}/{method.lower()}"
    media_schema = "/content/application~1json/schema"

    def validate(value, schema_ref):
        validator = Draft202012Validator({"$ref": schema_ref}, registry=registry,
                                         format_checker=FormatChecker())
        validator.validate(value)

    def locate(obj, default_ref):
        if "$ref" in obj:
            return resolver.lookup(obj["$ref"]).contents, uri + obj["$ref"]
        return obj, default_ref

    request = item["request"]
    assert request["method"] == method, "не совпал HTTP-метод"
    raw = request["url"]["raw"]
    prefix = "{{" + host + "}}"
    assert raw.startswith(prefix + "/"), "не совпал адрес владельца"
    url = urlsplit(raw[len(prefix):])
    pattern = re.sub(r"\{(\w+)\}", r"(?P<\1>[^/]+)", route)
    match = re.fullmatch(pattern, url.path)
    assert match, "путь не соответствует операции"
    headers = {h["key"].lower(): h["value"] for h in request["header"]}
    assert re.fullmatch(r"Bearer \{\{\w+Token\}\}", headers["authorization"]), "нужен токен роли"
    query = dict(parse_qsl(url.query, strict_parsing=True))
    parameters = [locate(p, f"{operation_ref}/parameters/{i}")
                  for i, p in enumerate(op.get("parameters", []))]
    assert query.keys() <= {p["name"] for p, _ in parameters if p["in"] == "query"}, "неизвестный параметр"
    for p, parameter_ref in parameters:
        where, name = p["in"], p["name"]
        value = {"path": match.groupdict(), "query": query, "header": headers}[where].get(
            name.lower() if where == "header" else name)
        if value is None:
            assert not p.get("required"), f"нет параметра {name}"
            continue
        schema, schema_ref = locate(p["schema"], parameter_ref + "/schema")
        validate(int(value) if schema.get("type") == "integer" else value, schema_ref)

    if "requestBody" in op:
        assert headers["content-type"] == "application/json"
        validate(json.loads(request["body"]["raw"]), operation_ref + "/requestBody" + media_schema)
    else:
        assert "body" not in request, "у этого метода нет тела запроса"
    assert item["response"], "нет примера ответа"
    for response in item["response"]:
        assert response["originalRequest"] == request, "ответ привязан к другому запросу"
        status = str(response["code"])
        _, response_ref = locate(op["responses"][status], f"{operation_ref}/responses/{status}")
        validate(json.loads(response["body"]), response_ref + media_schema)


def main():
    registry, operations = load_contracts()
    collection = json.loads(COLLECTION.read_text())
    covered = set()
    total = 0
    for folder in collection["item"]:
        for item in folder["item"]:
            name = item["name"]
            key = name.split(" · ", 1)[0]
            try:
                check_example(item, operations[key], registry)
            except Exception as exc:
                raise ValueError(f"{folder['name']} / {name}: {exc}") from exc
            if any(200 <= r["code"] < 300 for r in item["response"]):
                covered.add(key)
            total += 1
    missing = operations.keys() - covered
    if missing:
        raise ValueError(f"Нет успешного примера: {sorted(missing)}")
    print(f"Проверено методов — {len(covered)}, пар запрос/ответ — {total}. OK")


if __name__ == "__main__":
    main()
