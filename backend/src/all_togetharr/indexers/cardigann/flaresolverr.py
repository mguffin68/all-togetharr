from __future__ import annotations

import urllib.parse
from dataclasses import dataclass

import httpx

from all_togetharr.indexers.cardigann.client import CardigannError, ErrorKind

CHALLENGE_STATUSES = {403, 503}
CHALLENGE_SERVERS = {"cloudflare", "cloudflare-nginx", "ddos-guard"}
CHALLENGE_MARKERS = (
    "<title>Just a moment...</title>",
    "<title>Access denied</title>",
    "<title>Attention Required! | Cloudflare</title>",
    "error code: 1020",
    "<title>DDOS-GUARD</title>",
)


def is_challenge(response: httpx.Response) -> bool:
    # True only when ALL three hold:
    #   response.status_code in CHALLENGE_STATUSES
    #   response.headers.get("server", "").lower() in CHALLENGE_SERVERS
    #   any(marker in response.text for marker in CHALLENGE_MARKERS)
    if response.status_code not in CHALLENGE_STATUSES:
        return False
    if response.headers.get("server", "").lower() not in CHALLENGE_SERVERS:
        return False
    return any(marker in response.text for marker in CHALLENGE_MARKERS)


@dataclass(frozen=True)
class Solution:
    url: str
    status: int
    html: str
    cookies: dict[str, str]
    user_agent: str


class FlareSolverrClient:
    def __init__(self, base_url: str, *, transport: httpx.BaseTransport | None = None,
                 max_timeout_ms: int = 60000) -> None:
        self.base_url = base_url.rstrip("/")
        self.max_timeout_ms = max_timeout_ms
        self._client = httpx.Client(transport=transport, timeout=max_timeout_ms / 1000 + 10)

    def solve(self, method: str, url: str, data: dict[str, str] | None = None) -> Solution:
        body: dict[str, object] = {
            "cmd": "request.get",
            "url": url,
            "maxTimeout": self.max_timeout_ms,
        }
        if method.upper() == "POST":
            body["cmd"] = "request.post"
            body["postData"] = urllib.parse.urlencode(data or {})
        try:
            resp = self._client.post(self.base_url + "/v1", json=body)
        except httpx.TransportError:
            raise CardigannError(
                ErrorKind.UNREACHABLE,
                f"FlareSolverr unreachable at {self.base_url}",
            ) from None
        try:
            payload = resp.json()
        except ValueError:
            raise CardigannError(
                ErrorKind.BAD_RESPONSE, "FlareSolverr: invalid response"
            ) from None
        if not isinstance(payload, dict):
            raise CardigannError(
                ErrorKind.BAD_RESPONSE, "FlareSolverr: invalid response"
            )
        if resp.status_code >= 400 or payload.get("status") != "ok":
            message = payload.get("message") or f"HTTP {resp.status_code}"
            raise CardigannError(ErrorKind.BAD_RESPONSE, f"FlareSolverr: {message}")
        sol = payload["solution"]
        return Solution(
            url=sol["url"],
            status=int(sol["status"]),
            html=sol.get("response", ""),
            cookies={c["name"]: c["value"] for c in sol.get("cookies", [])},
            user_agent=sol.get("userAgent", ""),
        )

    def close(self) -> None:
        self._client.close()
