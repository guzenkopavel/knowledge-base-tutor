import json
import os

from fastapi.testclient import TestClient

from services.courses.contracts import CONTRACTS
from services.courses.http import create_app
from services.courses.storage import uid

PREFIX = "/v1/courses"


def fixture():
    return json.loads((CONTRACTS / "manifest.a1.json").read_text())


class Client:
    def __init__(self, token):
        self.c = TestClient(create_app(), base_url=os.environ["COURSES_ORIGIN"])
        self.c.headers["origin"] = os.environ["COURSES_ORIGIN"]
        self.login(token)

    def login(self, token):
        self.c.headers["x-csrf-token"] = self.post("/session", {"token": token})["csrf"]

    def post(self, path, body, v=None, key=None, status=None):
        h = {"idempotency-key": key or uid()}
        if v is not None:
            h["if-match"] = f'"{v}"'
        r = self.c.post(PREFIX + path, json=body, headers=h)
        assert r.status_code in ([status] if status else [200, 201, 202]), (
            path,
            r.status_code,
            r.json().get("code"),
        )
        return r.json()

    def get(self, path, status=None):
        r = self.c.get(PREFIX + path)
        assert r.status_code in ([status] if status else [200, 202]), (
            path,
            r.status_code,
        )
        return r.json()

    def publish(self, m):
        p = self.post("/previews", {"manifest": m})
        return self.post("/publications", {"digest": p["digest"]}, p["version"])[
            "editionId"
        ]
