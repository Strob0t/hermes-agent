"""``ParkedClarifyRepository``: clarify questions parked because no viewer could answer them when asked.

A producer turn (no person attached) that asks the clarify tool does not wait: its questions become one row, open
until a viewer answers or skips them or ``expires_at`` passes. The row keeps the question frame (``params``) and its
question ids, never the answer: the answer goes into the transcript as the admitted user message. ``settle`` moves an
open row to its terminal status once; a second settle of the same row is ``False``, so two settles never admit twice.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Mapping, Optional, Protocol, runtime_checkable

from persistence import JsonValue

__all__ = ["ParkedClarify", "ParkedClarifyRepository", "ParkedStatus"]

ParkedStatus = Literal["open", "answered", "skipped", "expired"]


@dataclass(frozen=True, slots=True)
class ParkedClarify:
    """One parked question batch: the server request id it replays under, its frame and its lifecycle."""

    request_id: str
    session_id: str
    params: Mapping[str, JsonValue]
    qids: tuple[str, ...]
    asked_at: float
    expires_at: float
    status: ParkedStatus
    settled_at: Optional[float]


@runtime_checkable
class ParkedClarifyRepository(Protocol):
    """Parked clarify questions of the bound profile's store."""

    def park(self, *, request_id: str, session_id: str, params: Mapping[str, JsonValue], qids: tuple[str, ...],
             asked_at: float, expires_at: float) -> None:
        """Store one open row; a second park of the same ``request_id`` changes nothing."""
        ...

    def get(self, request_id: str) -> Optional[ParkedClarify]:
        """The row of ``request_id`` in any status, or None."""
        ...

    def list_open(self, session_id: str) -> tuple[ParkedClarify, ...]:
        """The open rows of ``session_id``, oldest first."""
        ...

    def settle(self, request_id: str, status: ParkedStatus, *, settled_at: float) -> bool:
        """Move an open row to ``status``; False when it is not open (unknown, or settled before)."""
        ...

    def expire(self, *, before: float) -> tuple[ParkedClarify, ...]:
        """Expire every open row whose ``expires_at`` is at or before ``before``; the rows as they were."""
        ...

    def expire_session(self, session_id: str, *, settled_at: float) -> int:
        """Expire every open row of ``session_id`` (the session was deleted or reset); the count."""
        ...
