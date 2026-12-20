"""``ParkedClarifyRepository`` on SQLite: the ``parked_clarify`` rows of the bound profile's ``state.db``, each write
one statement through the store holder's writer."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Optional

from persistence import JsonValue
from persistence.conversation.parked_clarify import ParkedClarify, ParkedStatus

from .._backend import SQLiteStore, register_repository, translated

__all__ = ["SQLiteParkedClarifyRepository"]

_COLUMNS = "request_id, session_id, params_json, qids_json, asked_at, expires_at, status, settled_at"


def _record(row) -> ParkedClarify:
    return ParkedClarify(request_id=row[0], session_id=row[1], params=json.loads(row[2]),
                         qids=tuple(json.loads(row[3])), asked_at=row[4], expires_at=row[5], status=row[6],
                         settled_at=row[7])


class SQLiteParkedClarifyRepository:
    """Parked clarify questions of the bound profile's ``state.db``."""

    def __init__(self, store: SQLiteStore) -> None:
        self._store = store

    def park(self, *, request_id: str, session_id: str, params: Mapping[str, JsonValue], qids: tuple[str, ...],
             asked_at: float, expires_at: float) -> None:
        with translated():
            self._store.holder()._write_sql(
                f"INSERT OR IGNORE INTO parked_clarify ({_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, 'open', NULL)",
                (request_id, session_id, json.dumps(dict(params), ensure_ascii=False), json.dumps(list(qids)),
                 asked_at, expires_at))

    def get(self, request_id: str) -> Optional[ParkedClarify]:
        with translated():
            row = self._store.holder()._read_one(
                f"SELECT {_COLUMNS} FROM parked_clarify WHERE request_id = ?", (request_id,))
        return None if row is None else _record(row)

    def list_open(self, session_id: str) -> tuple[ParkedClarify, ...]:
        with translated():
            rows = self._store.holder()._read_all(
                f"SELECT {_COLUMNS} FROM parked_clarify WHERE status = 'open' AND session_id = ? "
                "ORDER BY asked_at, rowid", (session_id,))
        return tuple(_record(row) for row in rows)

    def settle(self, request_id: str, status: ParkedStatus, *, settled_at: float) -> bool:
        with translated():
            return self._store.holder()._write_rowcount(
                "UPDATE parked_clarify SET status = ?, settled_at = ? WHERE request_id = ? AND status = 'open'",
                (status, settled_at, request_id)) > 0

    def expire(self, *, before: float) -> tuple[ParkedClarify, ...]:
        def _do(conn):
            rows = conn.execute(f"SELECT {_COLUMNS} FROM parked_clarify WHERE status = 'open' AND expires_at <= ? "
                                "ORDER BY asked_at, rowid", (before,)).fetchall()
            conn.execute("UPDATE parked_clarify SET status = 'expired', settled_at = ? "
                         "WHERE status = 'open' AND expires_at <= ?", (before, before))
            return tuple(_record(row) for row in rows)
        with translated():
            return self._store.holder()._execute_write(_do)

    def expire_session(self, session_id: str, *, settled_at: float) -> int:
        with translated():
            return self._store.holder()._write_rowcount(
                "UPDATE parked_clarify SET status = 'expired', settled_at = ? WHERE status = 'open' AND session_id = ?",
                (settled_at, session_id))


register_repository("parked_clarify", SQLiteParkedClarifyRepository)
