"""Post-quantum TLS for Quillink's own hosts (PQC_TRANSITION_PLAN.md
Phase 3), mirroring the CLI's internal/client/pqtls.go: TLS 1.3 only and,
where this Python exposes group selection (3.15+, OpenSSL 3.5+), only the
hybrid key exchanges, so traffic recorded today can't be decrypted later by
a quantum computer. Other hosts keep httpx's defaults.

The rule switches itself off after HYBRID_TLS_REQUIRED_UNTIL, so a release
nobody updates fails open rather than breaking for good if the servers ever
stop offering the hybrid groups; move the date about 12 months out on each
release. QUILLINK_ALLOW_CLASSICAL_TLS=1 turns it off for development."""

from __future__ import annotations

import os
import ssl
from datetime import UTC, date, datetime
from urllib.parse import urlparse

import certifi

HYBRID_TLS_REQUIRED_UNTIL = date(2027, 12, 31)
# The CNSA-sized hybrid first, then the one Google's front end offers today.
HYBRID_GROUPS = "SecP384r1MLKEM1024:X25519MLKEM768"


def is_quillink_host(host: str) -> bool:
    if host in ("note-taking-app-prod.web.app", "note-taking-app-staging.web.app"):
        return True
    return host.endswith(".run.app") and host.startswith(("note-taking-app-", "notes-collab-"))


def hybrid_required(url: str, today: date | None = None) -> bool:
    if os.environ.get("QUILLINK_ALLOW_CLASSICAL_TLS") == "1":
        return False
    if not is_quillink_host(urlparse(url).hostname or ""):
        return False
    return (today or datetime.now(UTC).date()) <= HYBRID_TLS_REQUIRED_UNTIL


def verify_for(url: str) -> ssl.SSLContext | bool:
    """What to pass as httpx's `verify` for requests to `url`."""
    if not hybrid_required(url):
        return True
    ctx = ssl.create_default_context(cafile=certifi.where())
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    set_groups = getattr(ctx, "set_groups", None)
    if set_groups is not None:
        try:
            set_groups(HYBRID_GROUPS)
        except ssl.SSLError:
            # An OpenSSL without these groups: TLS 1.3 only, default groups.
            pass
    return ctx
