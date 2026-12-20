"""Thin wrapper over the /v1 REST API -- the same programmatic surface
the CLI and Developer-page "Try it" panel use, authenticated with a Bearer
credential (PAT or OAuth token, see auth.py)."""

from __future__ import annotations

from typing import Any

import httpx

from . import __version__, auth, tls
from .auth import QuillinkError


class QuillinkClient:
    def __init__(self) -> None:
        self._base = auth.api_base()
        auth.require_token()  # Fail at startup, not on the first tool call.
        # One client for the life of the server, so tool calls after the
        # first reuse the TLS connection. Tools run on worker threads;
        # httpx.Client is safe to share between them. The read timeout
        # leaves room for a cold backend start and a large export.
        self._http = httpx.Client(
            base_url=self._base,
            headers={
                "User-Agent": f"quillink-mcp/{__version__}",
                # Marks this as an AI reading, so the API leaves out anything
                # the user excluded from AI, even on a Personal Access Token.
                "X-Quillink-AI-Client": "quillink-mcp",
            },
            timeout=httpx.Timeout(60.0, connect=10.0),
            verify=tls.verify_for(self._base),
        )

    def _do_request(
        self, method: str, path: str, params: dict[str, Any] | None = None
    ) -> httpx.Response:
        params = {k: v for k, v in (params or {}).items() if v is not None}
        # Read per call: a login's access token is replaced every hour.
        resp = self._send(method, path, params, auth.require_token())
        if resp.status_code == 401 and auth.can_refresh():
            session = auth.stored_session()
            if session:
                resp = self._send(method, path, params, auth.refresh_session(session))
        if resp.status_code == 401:
            raise QuillinkError(
                "Quillink API rejected the credential (expired or revoked). "
                "Run `quillink-mcp login` again, or check QUILLINK_TOKEN."
            )
        if resp.status_code == 429:
            wait = resp.headers.get("Retry-After")
            hint = f"Try again in {wait} seconds." if wait else "Try again shortly."
            raise QuillinkError(f"Quillink rate limit reached. {hint}")
        if not resp.is_success:
            # Surface the API's own RFC 7807 `detail` (e.g. "Note not
            # found") instead of a generic httpx status-line message --
            # far more useful for an agent deciding what to do next.
            raise QuillinkError(auth.error_detail(resp))
        return resp

    def _send(self, method: str, path: str, params: dict[str, Any], token: str) -> httpx.Response:
        try:
            return self._http.request(
                method,
                f"/v1{path}",
                params=params,
                headers={"Authorization": f"Bearer {token}"},
            )
        except httpx.TimeoutException as exc:
            raise QuillinkError("Quillink API timed out. Try again shortly.") from exc
        except httpx.TransportError as exc:
            raise QuillinkError(f"Could not reach Quillink at {self._base}: {exc}") from exc

    def _request(self, method: str, path: str, params: dict[str, Any] | None = None) -> Any:
        return self._do_request(method, path, params).json()

    def get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        return self._request("GET", path, params)

    def get_text(self, path: str, params: dict[str, Any] | None = None) -> str:
        """Like get(), but for an endpoint that returns plain text/markdown
        or NDJSON rather than a single JSON document (see the export_*
        tools) -- .json() would fail to parse those."""
        return self._do_request("GET", path, params).text
