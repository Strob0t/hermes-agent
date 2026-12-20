"""In-memory reference implementation of ``ParkedClarifyRepository`` (test fixture).

Rows live under the ``"parked_clarify"`` key of the owning scope's namespace, in insertion order (the SQLite read
order for equal ``asked_at``)."""

from __future__ import annotations

from dataclasses import replace
from typing import Mapping, Optional

from persistence import JsonValue
from persistence.conversation.parked_clarify import ParkedClarify, ParkedStatus

from ..backend import InMemoryBackend, register_repository

__all__ = ["InMemoryParkedClarifyRepository"]


class InMemoryParkedClarifyRepository:
    """See module docstring; semantics follow persistence/conversation/parked_clarify.py exactly."""

    def __init__(self, backend: InMemoryBackend) -> None:
        self._backend = backend

    def _table(self) -> dict[str, ParkedClarify]:
        table: dict[str, ParkedClarify] = self._backend.scope_store(self._backend.scope).setdefault("parked_clarify", {})
        return table

    def park(self, *, request_id: str, session_id: str, params: Mapping[str, JsonValue], qids: tuple[str, ...],
             asked_at: float, expires_at: float) -> None:
        self._table().setdefault(request_id, ParkedClarify(
            request_id=request_id, session_id=session_id, params=dict(params), qids=tuple(qids), asked_at=asked_at,
            expires_at=expires_at, status="open", settled_at=None))

    def get(self, request_id: str) -> Optional[ParkedClarify]:
        return self._table().get(request_id)

    def list_open(self, session_id: str) -> tuple[ParkedClarify, ...]:
        rows = [row for row in self._table().values() if row.status == "open" and row.session_id == session_id]
        return tuple(sorted(rows, key=lambda row: row.asked_at))

    def settle(self, request_id: str, status: ParkedStatus, *, settled_at: float) -> bool:
        table = self._table()
        row = table.get(request_id)
        if row is None or row.status != "open":
            return False
        table[request_id] = replace(row, status=status, settled_at=settled_at)
        return True

    def expire(self, *, before: float) -> tuple[ParkedClarify, ...]:
        table = self._table()
        due = tuple(sorted((row for row in table.values() if row.status == "open" and row.expires_at <= before),
                           key=lambda row: row.asked_at))
        for row in due:
            table[row.request_id] = replace(row, status="expired", settled_at=before)
        return due

    def expire_session(self, session_id: str, *, settled_at: float) -> int:
        table = self._table()
        due = [row for row in table.values() if row.status == "open" and row.session_id == session_id]
        for row in due:
            table[row.request_id] = replace(row, status="expired", settled_at=settled_at)
        return len(due)


register_repository("parked_clarify", InMemoryParkedClarifyRepository)
