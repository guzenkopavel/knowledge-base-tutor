"""Regenerate HTTP and private schema artifacts without starting the lab."""

import json
import re
import sys

from ..contracts import CONTRACTS
from .contracts import ROUTES, Error
from .port import Command, Result, Snapshot


def generate():
    from .explanation_contracts import ROUTES as explanation_routes
    from .intent_contracts import ROUTES as intent_routes
    from .lesson_contracts import ROUTES as lesson_routes
    from .presentation_contracts import ROUTES as presentation_routes
    from .voice_routes import ROUTES as voice_routes

    schemas = {}
    paths = {}

    def content(model):
        name = model.__name__
        schema = model.model_json_schema(ref_template="#/components/schemas/{model}")
        schemas.update(schema.pop("$defs", {}))
        schemas[name] = schema
        return {
            "application/json": {"schema": {"$ref": "#/components/schemas/" + name}}
        }

    errors = {
        "401": "Session expired",
        "403": "Denied",
        "404": "Unavailable",
        "409": "Read current state. Do not retry conflicts with a different payload.",
        "422": "Invalid request",
        "503": "Read operation by original key after a timeout. Protected content stays unavailable.",
    }
    for name, (path, body, result) in (ROUTES | intent_routes | voice_routes | lesson_routes | presentation_routes | explanation_routes).items():
        params = [
            {
                "in": "path",
                "name": field,
                "required": True,
                "schema": {"type": "integer", "minimum": 0}
                if field == "offset"
                else {"type": "string", "minLength": 1},
            }
            for field in re.findall(r"{(\w+)}", path)
        ]
        op = {
            "operationId": name,
            "parameters": params,
            "responses": {
                "200": {
                    "description": "Authorized projection",
                    "content": content(result),
                },
                **{
                    status: {"description": description, "content": content(Error)}
                    for status, description in errors.items()
                },
            },
        }
        if body:
            op["requestBody"] = {"required": True, "content": content(body)}
            for header, pattern in [
                ("X-CSRF-Token", "^[a-f0-9]{64}$"),
                ("Idempotency-Key", "^[A-Za-z0-9_-]{8,128}$"),
                ("If-Match", '^"[0-9]+"$'),
            ]:
                params.append(
                    {
                        "in": "header",
                        "name": header,
                        "required": True,
                        "schema": {"type": "string", "pattern": pattern},
                    }
                )
        paths.setdefault("/v2/courses" + path, {})["post" if body else "get"] = op

    yield (
        "openapi.v2.json",
        {
            "openapi": "3.1.0",
            "info": {"title": "Persea Learning Core", "version": "2.0.0"},
            "security": [{"session": []}],
            "paths": paths,
            "components": {
                "schemas": schemas,
                "securitySchemes": {
                    "session": {
                        "type": "apiKey",
                        "in": "cookie",
                        "name": "courses_session",
                    }
                },
            },
        },
    )
    for model in (Command, Result, Snapshot):
        yield f"engine.{model.__name__.lower()}.v2.json", model.model_json_schema()


if __name__ == "__main__":
    for name, data in generate():
        file = CONTRACTS / name
        raw = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
        if "--check" in sys.argv:
            if file.read_text() != raw:
                raise SystemExit(f"stale: {name}")
        else:
            file.write_text(raw)
