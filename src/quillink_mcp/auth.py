"""Credential resolution and the OAuth 2.0 Device Authorization Grant login
flow -- mirrors gcp-note-taking-cli's internal/auth package so the two
tools behave identically, just in Python instead of Go. Kept in its own
keyring service ("quillink-mcp", not "quillink-cli") since this server
requests a narrower, read-only scope set than the CLI does.

Workspaces: an MCP server process is long-running and started once per
client config entry, so it resolves its workspace (if any) once, from
QUILLINK_WORKSPACE, at startup/first use -- there's no per-call
"--workspace" the way the CLI has one. To use multiple environments or
accounts at once in an MCP client, register one server entry per
workspace (e.g. "quillink-prod", "quillink-staging"), each with its own
QUILLINK_WORKSPACE value.

The workspace *registry* (name -> api_base/client_id, no secrets) is read
from ~/.config/quillink/workspaces.json -- the exact same file
gcp-note-taking-cli's `quillink workspace add/use` manages, so a
workspace defined once via the CLI is immediately visible here too. Each
tool still keeps its own separate keyring entry for the actual bearer
token, since they're different OS processes/security boundaries.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
import webbrowser
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
import keyring
from keyring.errors import KeyringError
from mcp.server.mcpserver.exceptions import ToolError

from . import tls


class QuillinkError(ToolError):
    """A failure the user or agent should read. It has to be a ToolError:
    the MCP SDK replaces any other exception's text with a generic message,
    which would hide reasons like the Zero-Knowledge refusal."""


KEYRING_SERVICE = "quillink-mcp"
KEYRING_USER = "default"

# A first-party client, defined in the backend's FIRST_PARTY_CLIENTS (see
# app/services/oauth_device.py), so it works on every environment with no
# registration step. SCOPES below must stay within its allowed_scopes.
DEFAULT_CLIENT_ID = "quillink-mcp"
DEFAULT_API_BASE = "https://note-taking-app-prod.web.app"

# Read-only: no notes:write/folders:write/tags:write/organizations:write,
# matching this server's tool set (see server.py -- no create/update/
# trash/invite/role-change tools).
SCOPES = [
    "notes:read",
    "attachments:read",
    "tasks:read",
    "canvases:read",
    "folders:read",
    "tags:read",
    "organizations:read",
]


def _workspace_registry_path() -> Path:
    return Path.home() / ".config" / "quillink" / "workspaces.json"


def _load_workspace_registry() -> dict[str, Any]:
    path = _workspace_registry_path()
    if not path.exists():
        return {"current": "", "workspaces": {}}
    try:
        data = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return {"current": "", "workspaces": {}}
    data.setdefault("workspaces", {})
    return data


def workspace_name() -> str:
    """QUILLINK_WORKSPACE env var only -- unlike the CLI, this server has
    no interactive "workspace use" of its own (see module docstring), so
    it never silently follows the CLI's persisted "current" workspace."""
    return os.environ.get("QUILLINK_WORKSPACE", "")


def _workspace() -> dict[str, Any] | None:
    name = workspace_name()
    if not name:
        return None
    workspace = _load_workspace_registry()["workspaces"].get(name)
    if workspace is None:
        # Falling back to the default here would quietly point a server
        # meant for one environment at production.
        raise QuillinkError(
            f"Unknown workspace {name!r} in QUILLINK_WORKSPACE. "
            f"Add it with `quillink workspace add {name}`."
        )
    return workspace


def _require_https(base: str) -> str:
    """Plain HTTP only to this machine (local backend): anywhere else the
    bearer token -- or, during login, the newly issued one -- would cross
    the network in clear text."""
    parsed = urlparse(base)
    if parsed.scheme == "https":
        return base
    if parsed.scheme == "http" and parsed.hostname in ("localhost", "127.0.0.1", "::1"):
        return base
    raise QuillinkError(
        f"Refusing to use API base {base!r}: it must use https "
        "(http is only allowed for localhost)."
    )


def api_base() -> str:
    env = os.environ.get("QUILLINK_API_BASE")
    if env:
        return _require_https(env.rstrip("/"))
    ws = _workspace()
    if ws and ws.get("api_base"):
        return _require_https(str(ws["api_base"]).rstrip("/"))
    return DEFAULT_API_BASE


def client_id() -> str:
    env = os.environ.get("QUILLINK_CLIENT_ID")
    if env:
        return env
    ws = _workspace()
    if ws and ws.get("client_id"):
        return str(ws["client_id"])
    return DEFAULT_CLIENT_ID


def _keyring_user() -> str:
    return workspace_name() or KEYRING_USER


def _credential_file() -> Path:
    name = workspace_name()
    if not name:
        return Path.home() / ".config" / "quillink-mcp" / "credential"
    return Path.home() / ".config" / "quillink-mcp" / "credentials" / name


# A login's access token lasts an hour; its refresh token gets the next
# pair and works once. Refresh a minute early so a call doesn't race expiry.
REFRESH_EARLY_SECONDS = 60


def save_session(token_response: dict[str, Any], client: str) -> str:
    """Stores a token response from /api/oauth/device/token (access and
    refresh token, expiry) and returns the access token."""
    expires_in = token_response.get("expires_in")
    session = {
        "access_token": token_response["access_token"],
        "refresh_token": token_response.get("refresh_token"),
        "expires_at": int(time.time()) + int(expires_in) if expires_in else None,
        "client_id": client,
    }
    save_token(json.dumps(session))
    return str(session["access_token"])


def stored_session() -> dict[str, Any] | None:
    """The stored sign-in as {access_token, refresh_token, expires_at,
    client_id}. A plain stored token (from before refresh tokens) has only
    access_token."""
    raw = _stored_token()
    if not raw:
        return None
    if raw.startswith("{"):
        try:
            session = json.loads(raw)
        except json.JSONDecodeError:
            return None
        return session if isinstance(session, dict) and session.get("access_token") else None
    return {"access_token": raw}


def _needs_refresh(session: dict[str, Any]) -> bool:
    expires_at = session.get("expires_at")
    if not session.get("refresh_token") or not isinstance(expires_at, (int, float)):
        return False
    return time.time() + REFRESH_EARLY_SECONDS >= expires_at


_refresh_lock = threading.Lock()


def refresh_session(stale: dict[str, Any]) -> str:
    """Swaps the stored refresh token for a new pair and returns the new
    access token. Tool calls run on worker threads: the lock lets one of
    them refresh and the rest pick up its result. Another process sharing
    the sign-in (a second MCP client) may refresh at the same moment; the
    server refuses the slower one, which then uses the pair already stored."""
    with _refresh_lock:
        current = stored_session()
        if current and current.get("refresh_token") != stale.get("refresh_token"):
            return str(current["access_token"])  # Another thread got there first.
        refresh_token = stale.get("refresh_token")
        if not refresh_token:
            raise _expired()
        base = api_base()
        client = str(stale.get("client_id") or client_id())
        try:
            resp = httpx.post(
                f"{base}/api/oauth/device/token",
                json={
                    "grant_type": "refresh_token",
                    "refresh_token": refresh_token,
                    "client_id": client,
                },
                timeout=30.0,
                verify=tls.verify_for(base),
            )
        except httpx.HTTPError as exc:
            raise QuillinkError(f"Could not reach Quillink at {base}: {exc}") from exc
        if resp.is_success:
            return save_session(resp.json(), client)
        if resp.status_code < 500:
            current = stored_session()
            if (
                current
                and current.get("refresh_token")
                and current.get("refresh_token") != refresh_token
            ):
                return str(current["access_token"])
            raise _expired()
        raise QuillinkError(f"Could not refresh the sign-in: {error_detail(resp)}")


def _expired() -> QuillinkError:
    return QuillinkError(
        "Your Quillink sign-in has expired or was revoked. Run `quillink-mcp login` again."
    )


def current_token() -> str | None:
    """load_token(), with a stored login's access token refreshed first
    once its hour is up."""
    env = os.environ.get("QUILLINK_TOKEN")
    if env:
        return env
    session = stored_session()
    if not session:
        return None
    if _needs_refresh(session):
        return refresh_session(session)
    return str(session["access_token"])


def can_refresh() -> bool:
    """A stored login (not a QUILLINK_TOKEN) with a refresh token."""
    if os.environ.get("QUILLINK_TOKEN"):
        return False
    session = stored_session()
    return bool(session and session.get("refresh_token"))


def save_token(token: str) -> None:
    try:
        keyring.set_password(KEYRING_SERVICE, _keyring_user(), token)
        return
    except KeyringError:
        pass
    path = _credential_file()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Created 0600 from the start -- never readable by others, not even
    # briefly (an existing file is tightened before it's rewritten).
    if path.exists():
        path.chmod(0o600)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(token)


def load_token() -> str | None:
    """Resolution order: QUILLINK_TOKEN env var (a PAT, for quick/CI use)
    -> OS keyring (scoped to QUILLINK_WORKSPACE, if set) -> credential
    file -> None (caller should run login())."""
    if os.environ.get("QUILLINK_TOKEN"):
        return os.environ["QUILLINK_TOKEN"]
    session = stored_session()
    return str(session["access_token"]) if session else None


def _stored_token() -> str | None:
    try:
        token = keyring.get_password(KEYRING_SERVICE, _keyring_user())
        if token:
            return token
    except KeyringError:
        pass
    path = _credential_file()
    if path.exists():
        return path.read_text().strip()
    return None


def delete_token() -> None:
    try:
        keyring.delete_password(KEYRING_SERVICE, _keyring_user())
    except KeyringError:
        pass
    path = _credential_file()
    if path.exists():
        path.unlink()


def logout() -> bool:
    """Revokes the stored login on the server, then forgets it, so signing
    out actually kills the token. A QUILLINK_TOKEN PAT is left alone: it
    isn't this tool's to revoke. False if the server couldn't be told."""
    revoked = True
    session = stored_session()
    if session:
        try:
            base = api_base()

            def revoke(token: str) -> httpx.Response:
                return httpx.post(
                    f"{base}/v1/auth/revoke",
                    headers={"Authorization": f"Bearer {token}"},
                    timeout=30.0,
                    verify=tls.verify_for(base),
                )

            resp = revoke(str(session["access_token"]))
            if resp.status_code == 401 and session.get("refresh_token"):
                # The hour ran out, but the refresh token would still work:
                # refresh, then revoke the whole sign-in.
                try:
                    resp = revoke(refresh_session(session))
                except QuillinkError:
                    pass  # Already expired or revoked.
            # 401: the token was already expired or revoked.
            revoked = resp.is_success or resp.status_code == 401
        except (httpx.HTTPError, QuillinkError):
            revoked = False
    delete_token()
    return revoked


def error_detail(resp: httpx.Response) -> str:
    """The API's own message for a failed response: `detail` from RFC 7807
    bodies, `error` from the rate limiter, else the status line."""
    try:
        body = resp.json()
    except ValueError:
        body = None
    message = (body.get("detail") or body.get("error")) if isinstance(body, dict) else None
    if resp.status_code == 423 and message == "folder_locked":
        # An item in a password-locked folder (backend folder_locks.py):
        # those open only in the app, never through the API.
        return "This item is in a locked folder. Unlock the folder in the Quillink app to read it."
    return str(message) if message else f"{resp.status_code} {resp.reason_phrase}"


def _browser_available() -> bool:
    """Not over SSH (the page would open on the remote machine, if
    anywhere); webbrowser itself handles a missing desktop session."""
    return not (os.environ.get("SSH_CONNECTION") or os.environ.get("SSH_TTY"))


def _open_sign_in_page(url: str) -> bool:
    """Opens the server-sent sign-in link, http(s) only: anything else
    (a file path, a custom scheme) must never reach the OS opener."""
    parsed = urlparse(url)
    if parsed.scheme not in ("https", "http") or not parsed.netloc:
        return False
    try:
        return webbrowser.open(url)
    except webbrowser.Error:
        return False


def device_login(open_browser: bool = False) -> str:
    """Runs RFC 8628 device authorization: request a code, print it for
    the user, poll until they approve it in a browser. Mirrors the CLI's
    auth.Login exactly (same endpoints, same polling/backoff behavior),
    including opening the sign-in page when open_browser is set."""
    base = api_base()
    with httpx.Client(base_url=base, timeout=30.0, verify=tls.verify_for(base)) as client:
        code_resp = client.post(
            "/api/oauth/device/code",
            json={"client_id": client_id(), "scope": SCOPES},
        )
        if not code_resp.is_success:
            raise QuillinkError(f"Device login failed: {error_detail(code_resp)}")
        code = code_resp.json()

        print(
            f"Go to {code['verification_uri']} and enter code: {code['user_code']}",
            file=sys.stderr,
        )
        if (
            open_browser
            and _browser_available()
            and _open_sign_in_page(code["verification_uri_complete"])
        ):
            print("Opened your browser. Check the code there matches this one.", file=sys.stderr)
        else:
            print(f"Or open {code['verification_uri_complete']} directly.", file=sys.stderr)
        print("Waiting for confirmation...", file=sys.stderr)

        interval = code.get("interval") or 5
        deadline = time.time() + code.get("expires_in", 600)

        while time.time() < deadline:
            time.sleep(interval)
            try:
                token_resp = client.post(
                    "/api/oauth/device/token",
                    json={
                        "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                        "device_code": code["device_code"],
                        "client_id": client_id(),
                    },
                )
            except httpx.TransportError:
                continue  # A network blip shouldn't cost the pending approval.
            if token_resp.status_code == 200:
                return save_session(token_response=token_resp.json(), client=client_id())

            detail = error_detail(token_resp)
            if detail == "authorization_pending":
                continue
            if detail == "slow_down":
                interval += 5
                continue
            if detail == "access_denied":
                raise QuillinkError("Login denied in the browser.")
            raise QuillinkError(f"Device login failed: {detail}")

    raise QuillinkError("Device code expired before login was confirmed.")


def require_token() -> str:
    """Never starts a login itself: the server runs under an MCP client
    that hides stderr, so a device code printed here would go unseen while
    the tool call hung until it expired."""
    token = current_token()
    if token:
        return token
    raise QuillinkError("Not signed in. Run `quillink-mcp login`, or set QUILLINK_TOKEN.")
