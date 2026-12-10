"""Parse a ``HERMES_REDACT_SECRETS`` value (finding bd9cd5882864)."""

from __future__ import annotations


def redaction_flag_enabled(raw: object) -> bool:
    """Unset or blank (a bare ``HERMES_REDACT_SECRETS=`` line in a .env or compose file) keeps the
    secure default ON; only an explicit non-truthy value opts out."""
    value = "" if raw is None else str(raw).strip().lower()
    return value in {"1", "true", "yes", "on"} if value else True
