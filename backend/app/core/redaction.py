"""Removes credentials from build output before it is stored or shown.

Two layers:
1. Known values: the project's environment variables for this build, the short-lived GitHub
   token, and the platform's own secrets. Each is replaced wherever it appears.
2. Shapes that are credentials whatever their value: tokens with a well-known prefix, the
   password part of a URL, Authorization headers and private key blocks.

Neither layer can catch a secret the build transforms first (for example, prints in base64).
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from urllib.parse import quote

MASK = "[redacted]"
# Values shorter than this, and a few words that are almost never secret, are left alone:
# replacing every "1" or "true" in a log would make it unreadable without hiding anything.
MIN_SECRET_LENGTH = 4
_HARMLESS = {"true", "false", "null", "none", "yes", "no", "on", "off", "test", "prod"}

_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    # https://user:password@host and similar.
    (re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://)[^\s/:@]+:[^\s/@]+@"), rf"\1{MASK}@"),
    # GitHub tokens: personal, OAuth, user-to-server, server-to-server, refresh, fine-grained.
    (re.compile(r"\b(?:gh[opusr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b"), MASK),
    (re.compile(r"\bnpm_[A-Za-z0-9]{30,}\b"), MASK),
    (re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"), MASK),
    (re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}\b"), MASK),
    (re.compile(r"\bsk-(?:ant-|proj-|live_|test_)?[A-Za-z0-9_-]{20,}\b"), MASK),
    (re.compile(r"(?i)\b(authorization\s*[:=]\s*(?:bearer|basic|token)\s+)\S+"), rf"\1{MASK}"),
    (re.compile(r"(?i)(x-access-token:)[^\s@]+"), rf"\1{MASK}"),
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*"), MASK),
    (re.compile(r"(?i)\b(_authToken\s*=\s*)\S+"), rf"\1{MASK}"),
]


def _worth_hiding(value: str) -> bool:
    stripped = value.strip()
    return len(stripped) >= MIN_SECRET_LENGTH and stripped.lower() not in _HARMLESS


class Redactor:
    def __init__(self, secrets: Iterable[str] = ()) -> None:
        literals: set[str] = set()
        for secret in secrets:
            if not secret:
                continue
            # A multi-line value can be printed one line at a time.
            for part in [secret, *secret.splitlines()]:
                part = part.strip()
                if _worth_hiding(part):
                    literals.add(part)
                    encoded = quote(part, safe="")
                    if encoded != part:
                        literals.add(encoded)
        # Longest first, so a secret that contains another is hidden whole.
        ordered = sorted(literals, key=len, reverse=True)
        self._literal = re.compile("|".join(re.escape(s) for s in ordered)) if ordered else None

    def __call__(self, text: str) -> str:
        if self._literal is not None:
            text = self._literal.sub(MASK, text)
        for pattern, replacement in _PATTERNS:
            text = pattern.sub(replacement, text)
        return text
