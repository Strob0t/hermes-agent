"""Terminal tool glue for secure-input refs (``security.secure_input.enabled``).

Checks run before a ref is touched; ``resolve_secret_refs`` is the last step before the command runs, so a
refused or denied command never burns a single-use ref. Values only ever travel to ``env.execute``
(stdin pipe, spawn env); no result, error or log text built here carries one.
"""
from __future__ import annotations

import copy
import re
from typing import Optional

from agent.secure_input_broker import SecretBrokerError, consume_secrets, secure_input_enabled

_ENV_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_RESERVED_ENV_NAMES = frozenset({
    "PATH", "HOME", "IFS", "ENV", "BASH_ENV", "SHELLOPTS", "BASHOPTS", "PS4", "PROMPT_COMMAND"})
_RESERVED_ENV_PREFIXES = ("LD_", "DYLD_", "HERMES_")

_PROPERTIES = {
    "stdin_secret_ref": {
        "type": "string",
        "description": "secret_ref from request_secure_input, piped to a foreground command's stdin. Local backend only.",
    },
    "env_secret_refs": {
        "type": "object",
        "additionalProperties": {"type": "string"},
        "description": "Env var name -> secret_ref from request_secure_input, set for this foreground command only. Local backend only.",
    },
}


def schema_overrides(base_schema: dict) -> Optional[dict]:
    """Dynamic terminal schema with the ref parameters, or None while the key is off."""
    if not secure_input_enabled():
        return None
    parameters = copy.deepcopy(base_schema["parameters"])
    parameters["properties"].update(copy.deepcopy(_PROPERTIES))
    return {"parameters": parameters}


def refusal(stdin_secret_ref, env_secret_refs, *, background: bool, env_type: str) -> Optional[str]:
    """Why these refs cannot be used with this call, or None. Touches no ref."""
    if not (stdin_secret_ref or env_secret_refs):
        return None
    if not secure_input_enabled():
        return "secure input refs are disabled (security.secure_input.enabled is off)."
    if env_type != "local":
        return "secure input refs are only supported on the local terminal backend."
    if background:
        return "secure input refs are only supported for foreground terminal commands."
    if env_secret_refs is not None and not isinstance(env_secret_refs, dict):
        return "env_secret_refs must map env var names to secret_ref strings."
    for name in env_secret_refs or {}:
        key = str(name or "").strip()
        if not _ENV_NAME_RE.match(key) or key in _RESERVED_ENV_NAMES or key.startswith(_RESERVED_ENV_PREFIXES):
            return f"env_secret_refs: env var name {key!r} is not allowed."
    return None


def resolve_secret_refs(stdin_secret_ref, env_secret_refs, *, session_key: str) -> tuple[Optional[str], dict[str, str]]:
    """Consume the refs, all or none. Raises ValueError (the message holds no value) when one is unusable."""
    names = [str(name).strip() for name in (env_secret_refs or {})]
    refs = ([stdin_secret_ref] if stdin_secret_ref else []) + [str(ref) for ref in (env_secret_refs or {}).values()]
    try:
        values = consume_secrets(refs, consumer="terminal", session_key=session_key)
    except SecretBrokerError as exc:
        raise ValueError(f"Invalid secure input ref: {exc}") from None
    stdin_value = values.pop(0) if stdin_secret_ref else None
    return stdin_value, dict(zip(names, values))
