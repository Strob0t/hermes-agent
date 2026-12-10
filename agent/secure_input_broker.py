"""Ephemeral secure input broker (``security.secure_input.enabled``).

A UI surface collects a secret for the model; the raw value never enters the transcript. It lives in
process memory only and the model gets an opaque ``secret://session/...`` ref that the terminal tool
consumes once, inside the session that asked for it, before the TTL ends.

The exact value stays registered for redaction until the record expires, so a child process that echoes
it after the single-use ref is spent is still scrubbed from every model-facing text (``agent.redact``).
"""
from __future__ import annotations

import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Iterable

_REF_PREFIX = "secret://session/"
_DEFAULT_TTL_SECONDS = 600
_MAX_TTL_SECONDS = 3600
_MAX_LIVE_RECORDS = 64
REDACTED_SECURE_INPUT = "[REDACTED SECURE INPUT]"


class SecretBrokerError(ValueError):
    """A secure-input ref cannot be used. The message never carries a secret value."""


@dataclass
class _Record:
    value: str
    purpose: str
    session_key: str
    expires_at: float
    allowed_consumers: frozenset[str] = field(default_factory=lambda: frozenset({"terminal"}))
    consumed: bool = False


_lock = threading.Lock()
_records: dict[str, _Record] = {}
_redaction_values: dict[str, float] = {}


def secure_input_enabled(config: dict | None = None) -> bool:
    """``security.secure_input.enabled``; only ``True`` enables."""
    if config is None:
        try:
            from hermes_cli.config import load_config_readonly
            config = load_config_readonly()
        except Exception:  # health: allow BLE001 -- the opt-in must fail closed (off) on any config read error
            return False
    security = config.get("security") if isinstance(config, dict) else None
    section = security.get("secure_input") if isinstance(security, dict) else None
    return isinstance(section, dict) and section.get("enabled") is True


def _clamp_ttl(ttl_seconds) -> int:
    try:
        ttl = int(ttl_seconds or _DEFAULT_TTL_SECONDS)
    except (TypeError, ValueError):
        ttl = _DEFAULT_TTL_SECONDS
    return max(1, min(ttl, _MAX_TTL_SECONDS))


def _purge_locked(now: float) -> None:
    for ref in [r for r, rec in _records.items() if rec.expires_at <= now]:
        del _records[ref]
    for value in [v for v, expires_at in _redaction_values.items() if expires_at <= now]:
        del _redaction_values[value]


def register_secret(value: str, *, purpose: str, session_key: str, ttl_seconds=None,
                    allowed_consumers: Iterable[str] = ("terminal",)) -> dict:
    """Keep *value* in memory for this session and return the redacted metadata with its ref."""
    if not isinstance(value, str) or not value:
        raise SecretBrokerError("secure input was empty or cancelled")
    ttl = _clamp_ttl(ttl_seconds)
    now = time.time()
    ref = _REF_PREFIX + secrets.token_urlsafe(18)
    record = _Record(value=value, purpose=str(purpose or "secure_input"), session_key=str(session_key or ""),
                     expires_at=now + ttl, allowed_consumers=frozenset(allowed_consumers))
    with _lock:
        _purge_locked(now)
        if len(_records) >= _MAX_LIVE_RECORDS:
            raise SecretBrokerError("too many live secure input refs; use or wait for the existing ones")
        _records[ref] = record
        _redaction_values[value] = max(_redaction_values.get(value, 0.0), record.expires_at)
    return {"secret_ref": ref, "purpose": record.purpose, "ttl_seconds": ttl, "single_use": True}


def _usable_locked(ref: str, consumer: str, session_key: str) -> _Record:
    record = _records.get(ref) if ref.startswith(_REF_PREFIX) else None
    if record is None:
        raise SecretBrokerError("secure input reference not found or expired")
    if record.session_key != session_key:
        raise SecretBrokerError("secure input reference belongs to another session")
    if consumer not in record.allowed_consumers:
        raise SecretBrokerError(f"secure input reference is not scoped for {consumer!r}")
    if record.consumed:
        raise SecretBrokerError("secure input reference has already been consumed")
    return record


def consume_secrets(secret_refs: Iterable[str], *, consumer: str, session_key: str) -> list[str]:
    """Values for a trusted tool runtime, in order. All or none: every ref must be usable (one use, this
    session, this consumer, before the TTL) before any is spent, so a bad ref never burns a good one."""
    refs = [str(ref or "").strip() for ref in secret_refs]
    if len(set(refs)) != len(refs):
        raise SecretBrokerError("a secure input reference was given twice")
    with _lock:
        _purge_locked(time.time())
        records = [_usable_locked(ref, consumer, str(session_key or "")) for ref in refs]
        for record in records:
            record.consumed = True
        return [record.value for record in records]


def redact_secure_input_values(text: str) -> str:
    """Replace every live broker value in *text*, longest first (a substring never shadows its superstring)."""
    if not _redaction_values or not isinstance(text, str) or not text:
        return text
    with _lock:
        _purge_locked(time.time())
        values = sorted(_redaction_values, key=len, reverse=True)
    for value in values:
        if value in text:
            text = text.replace(value, REDACTED_SECURE_INPUT)
    return text


def clear_all() -> None:
    with _lock:
        _records.clear()
        _redaction_values.clear()
