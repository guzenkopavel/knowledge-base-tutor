"""Synchronous product adapter. Never resend a command on a transport failure."""

import httpx

from . import wire
from .auth import Failure


class Client:
    def __init__(
        self,
        base_url: str,
        token: str,
        tenant: str,
        subject: str = "",
        *,
        transport=None,
        timeout=5,
    ):
        url = httpx.URL(base_url)
        if url.scheme != "https" and not (
            url.scheme == "http" and url.host in {"127.0.0.1", "localhost", "::1"}
        ):
            raise ValueError("Use TLS or a loopback Library endpoint")
        if not token or not url.host or url.userinfo or url.query or url.fragment:
            raise ValueError("Invalid Library connection")
        self.tenant = tenant
        self.subject = subject
        self._http = httpx.Client(
            base_url=url,
            headers={"Authorization": "Bearer " + token},
            follow_redirects=False,
            trust_env=False,
            transport=transport,
            timeout=timeout,
        )

    def close(self):
        self._http.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def call(self, operation, body=None, *, key="", **params):
        wire.check_input(operation, body, self.tenant, self.subject, key, params)
        method, path, _ = wire.ROUTES[operation]
        headers = {"X-Tenant-Id": self.tenant}
        if self.subject:
            headers["X-Subject-Id"] = self.subject
        if key:
            headers["Idempotency-Key"] = key
        if "id" in params:
            path = path.format(id=params.pop("id"))
        try:
            response = self._http.request(
                method, path, params=params, headers=headers, json=body
            )
            if (
                response.headers.get("Content-Type", "").partition(";")[0]
                != "application/json"
            ):
                wire.unavailable()
            data = wire.decode(response.content)
        except (httpx.HTTPError, TypeError, ValueError, RecursionError):
            raise Failure(503, "unavailable") from None
        if response.status_code != 200:
            if not wire.validator("Error").is_valid(data):
                wire.unavailable()
            if data["code"] not in wire.ERRORS.get(response.status_code, set()):
                wire.unavailable()
            raise Failure(response.status_code, data["code"])
        return wire.check_output(operation, body, data)
