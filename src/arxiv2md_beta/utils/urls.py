"""Credential-bearing URL handling shared by logging and web article identity.

Signed/share URLs carry secrets in the query string (``?token=...``). The
same key set must drive both the log redaction and the identity persisted in
``.arxiv2md-paper`` / ``index.md``; keeping two copies let one path get fixed
while the other kept leaking.
"""

from __future__ import annotations

import re

# Lowercase query-parameter names treated as credentials.
SENSITIVE_QUERY_KEYS = frozenset(
    {"token", "access_token", "auth", "key", "api_key", "apikey", "secret", "signature", "sig", "sn"}
)

_SENSITIVE_QUERY_RE = re.compile(
    r"([?&](?:" + "|".join(sorted(map(re.escape, SENSITIVE_QUERY_KEYS))) + r")=)[^&\s]+",
    re.IGNORECASE,
)


def redact_sensitive_query(text: str) -> str:
    """Mask credential-bearing query parameters in *text* (URL or command line)."""
    return _SENSITIVE_QUERY_RE.sub(r"\1***", text)
