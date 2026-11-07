"""CLI entrypoint. Running `quillink-mcp` with no arguments starts the MCP
server itself (stdio transport, what an MCP client like Claude Desktop
actually invokes) -- `login`/`logout`/`status` are one-off setup commands a
person runs by hand, mirroring `quillink login`/`quillink logout` in the
CLI."""

from __future__ import annotations

import argparse
import os
import sys

import httpx

from . import __version__, auth
from .client import QuillinkClient
from .server import run as run_server


def _login(no_browser: bool) -> None:
    auth.device_login(open_browser=not no_browser and not os.environ.get("QUILLINK_NO_BROWSER"))
    print("Logged in.", file=sys.stderr)


def _logout() -> None:
    if auth.logout():
        print("Logged out.", file=sys.stderr)
    else:
        print(
            "Logged out here, but couldn't reach Quillink to revoke the token. "
            "Revoke it in Settings > Developer.",
            file=sys.stderr,
        )


def _status() -> None:
    """Checks the setup end to end, the same way a tool call would."""
    client = QuillinkClient()
    account = client.get("/status")
    zk = client.get("/zk/status").get("security_tier") == "zero_knowledge"
    print(f"Signed in as {account.get('email')} ({account.get('plan')} plan)")
    print(f"API: {auth.api_base()}")
    print(f"Credential: {account.get('credential_type')}")
    missing = sorted(set(auth.SCOPES) - set(account.get("scopes") or []))
    if missing:
        print(f"Missing scopes, so some tools will fail: {', '.join(missing)}")
    if zk:
        print("Zero-Knowledge account: content tools aren't available here.")


def main() -> None:
    parser = argparse.ArgumentParser(prog="quillink-mcp")
    parser.add_argument("--version", action="version", version=__version__)
    subparsers = parser.add_subparsers(dest="command")
    login = subparsers.add_parser("login", help="Sign in via the browser (OAuth device flow)")
    login.add_argument(
        "--no-browser",
        action="store_true",
        help="print the sign-in link instead of opening the browser",
    )
    subparsers.add_parser("logout", help="Revoke and forget the stored credential")
    subparsers.add_parser("status", help="Check the sign-in and show the account it uses")
    args = parser.parse_args()

    if args.command is None:
        run_server()
        return

    try:
        if args.command == "login":
            _login(args.no_browser)
        elif args.command == "logout":
            _logout()
        else:
            _status()
    except (auth.QuillinkError, httpx.HTTPError) as exc:
        sys.exit(f"Error: {exc}")


if __name__ == "__main__":
    main()
