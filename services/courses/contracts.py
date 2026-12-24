"""Reuse the wire schemas for both request validation and response tests."""

import json
from functools import lru_cache
from pathlib import Path

from jsonschema import Draft202012Validator

CONTRACTS = Path(__file__).resolve().parents[2] / "packages/courses-contracts"
API = json.loads((CONTRACTS / "openapi.json").read_text())


class Failure(Exception):
    def __init__(self, status: int = 404, code: str = "unavailable", **details):
        super().__init__(code)
        self.status = status
        self.body = {"code": code, **details}


@lru_cache
def validator(name: str) -> Draft202012Validator:
    schemas = API["components"]["schemas"]
    if name not in schemas:
        raise KeyError(name)
    return Draft202012Validator(
        {"components": API["components"], "$ref": f"#/components/schemas/{name}"}
    )


def check(name: str, value: object):
    error = next(validator(name).iter_errors(value), None)
    if error:
        # Never reflect a bad value or the submitted object in diagnostics.
        raise Failure(422, "invalid_input", field=".".join(map(str, error.path)))
