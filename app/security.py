"""Host and Origin guard for an unauthenticated, local-first app (review WR-01).

Two checks, both in one pure-ASGI middleware (pure ASGI so the SSE stream is never buffered):

1. Host allow-list. A DNS-rebinding page reaches 127.0.0.1 under its own hostname, so any
   request whose Host is not on the list is refused with 400 before a route runs.
2. Same-origin writes. A browser attaches an Origin header to cross-site POST/PUT/PATCH/DELETE
   (even body-less "simple" ones). If one is present and is not this app's own origin the
   request is refused with 403. Requests with no Origin (curl, tests, same-origin GET) pass.
"""

from urllib.parse import urlsplit

from starlette.responses import PlainTextResponse
from starlette.types import ASGIApp, Receive, Scope, Send

# Always allowed: how the app is reached on the machine that runs it.
LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "[::1]"})
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def parse_allowed_hosts(extra: str) -> tuple[frozenset[str], tuple[str, ...]]:
    """Split a comma-separated ALLOWED_HOSTS value into exact hosts and '*.suffix' patterns."""
    exact: set[str] = set(LOCAL_HOSTS)
    suffixes: list[str] = []
    if extra.strip() == "*":
        return frozenset({"*"}), ()  # any host: the default for the judges' compose run
    for raw in extra.split(","):
        item = raw.strip().lower()
        if not item:
            continue
        if item.startswith("*."):
            suffixes.append(item[1:])  # keep the leading dot: ".trycloudflare.com"
        else:
            exact.add(item)
    return frozenset(exact), tuple(suffixes)


def _hostname(host_header: str) -> str:
    """Host header without its port; IPv6 literals keep their brackets."""
    host = host_header.strip().lower()
    if host.startswith("["):
        end = host.find("]")
        return host[: end + 1] if end != -1 else host
    return host.split(":", 1)[0]


class HostOriginGuard:
    def __init__(self, app: ASGIApp, allowed_hosts: str = "") -> None:
        self.app = app
        self.exact, self.suffixes = parse_allowed_hosts(allowed_hosts)

    def _host_ok(self, host_header: str) -> bool:
        name = _hostname(host_header)
        if not name:
            return False
        return "*" in self.exact or name in self.exact or any(name.endswith(s) for s in self.suffixes)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return

        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        host = headers.get("host", "")
        if not self._host_ok(host):
            await self._refuse(scope, receive, send, 400, "Invalid host header")
            return

        if scope["type"] == "http" and scope["method"] not in SAFE_METHODS:
            origin = headers.get("origin")
            if origin is not None and urlsplit(origin).netloc.lower() != host.strip().lower():
                await self._refuse(scope, receive, send, 403, "Cross-origin write refused")
                return

        await self.app(scope, receive, send)

    @staticmethod
    async def _refuse(scope: Scope, receive: Receive, send: Send, status: int, text: str) -> None:
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        await PlainTextResponse(text, status_code=status)(scope, receive, send)
