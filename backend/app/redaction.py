"""Best-effort secret redaction for text handed to agents or LLMs.

Pattern matching cannot guarantee that every secret is removed. It reduces accidental
exposure of common credential shapes; it is not a substitute for not logging secrets.
"""

import re

from app.settings import settings

MASK = "[REDACTED]"

_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(
            r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|\Z)",
            re.S,
        ),
        "[REDACTED_PRIVATE_KEY]",
    ),
    # scheme://user:password@host
    (re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://)[^/\s:@]+:[^/\s@]+@"), r"\1" + MASK + "@"),
    (re.compile(r"(?i)\b(bearer|basic|token)\s+[A-Za-z0-9._~+/=-]{8,}"), r"\1 " + MASK),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}"), MASK),
    (re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"), MASK),
    (re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})"), MASK),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"), MASK),
    (re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"), MASK),
    # password=..., "api_key": "...", SPRING_DATASOURCE_PASSWORD: ...
    (
        re.compile(
            r"(?i)([\w.-]*(?:password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key"
            r"|private[_-]?key|credential|session[_-]?id|cookie)[\w.-]*)"
            r"([\"']?\s*[:=]\s*)([\"']?)([^\s\"',;&}]+)"
        ),
        r"\1\2\3" + MASK,
    ),
    (re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"), "[REDACTED_EMAIL]"),
]


def _configured_secrets() -> list[str]:
    values = [
        settings.healops_api_token,
        settings.healops_worker_token,
        settings.healops_agent_token,
        settings.llm_api_key,
    ]
    # Very short values would mask ordinary words; real credentials are long.
    return sorted({v for v in values if v and len(v) >= 8}, key=len, reverse=True)


def redact(text: str | None) -> tuple[str, int]:
    """Return (redacted_text, number_of_replacements)."""
    if not text:
        return "", 0
    count = 0
    for secret in _configured_secrets():
        if secret in text:
            count += text.count(secret)
            text = text.replace(secret, MASK)
    for pattern, replacement in _PATTERNS:
        text, n = pattern.subn(replacement, text)
        count += n
    return text, count
