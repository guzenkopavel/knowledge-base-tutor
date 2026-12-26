"""Private stdio bridge. Copied into the confined runtime with its broker ticket."""
import json
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Literal

from mcp.server.fastmcp import FastMCP

mcp = FastMCP("persea")
ticket = json.loads(Path(__file__).with_name("ticket.json").read_text())


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())


def invoke(operation: str, args: dict, scope_ticket: str) -> str:
    request = urllib.request.Request(
        ticket["url"], data=json.dumps({"operation": operation, "args": args, "ticket": scope_ticket}).encode(),
        headers={"Authorization": "Bearer " + ticket["token"], "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with opener.open(request, timeout=30) as response:
            return response.read(65536).decode()
    except (OSError, ValueError, urllib.error.URLError):
        return '{"status":"denied"}'


@mcp.tool()
def lesson_options(goal: str, scopeTicket: str, offset: int | None = None) -> str:
    """Find authorized lesson objects for a presentation goal."""
    return invoke("options", {"goal": goal, **({"offset": offset} if offset is not None else {})}, scopeTicket)


@mcp.tool()
def lesson_present(optionId: str, scopeTicket: str, address: dict[str, Any] | None = None,
                   arguments: dict[str, Any] | None = None,
                   panels: list[Literal["position", "distance"]] | None = None) -> str:
    """Queue a view or perform an available action using its short ID from lesson options or observation."""
    return invoke("present", {"optionId": optionId, **({"address": address} if address is not None else {}),
                              **({"arguments": arguments} if arguments is not None else {}),
                              **({"panels": panels} if panels is not None else {})}, scopeTicket)


@mcp.tool()
def lesson_observe(presentationId: str, scopeTicket: str) -> str:
    """Read the last confirmed client delivery for your presentation."""
    return invoke("observe", {"presentationId": presentationId}, scopeTicket)


if __name__ == "__main__":
    mcp.run(transport="stdio")
