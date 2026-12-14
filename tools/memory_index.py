"""Opt-in hot/warm/cold SQLite index for the built-in memory files (``memory.tiered.enabled``).

The index only stores tier metadata per MEMORY.md / USER.md entry; the files stay the source of truth
and are never rewritten. When enabled, the frozen session snapshot lists hot entries first, then warm,
then cold. The order is computed once at session start, so the prompt cache rule holds.
"""

from __future__ import annotations

import hashlib
import re
import sqlite3
import time
from pathlib import Path
from typing import Any

from approval.threat_patterns import scan_for_threats
from hermes_constants import get_hermes_home, mkdir_under_hermes_home
from tools.memory_tool_store import ENTRY_DELIMITER

_TARGET_FILES = {"memory": "MEMORY.md", "user": "USER.md"}
_TIER_RANK = {"hot": 0, "warm": 1, "cold": 2}
_HOT_DAYS, _WARM_DAYS = 14, 90
_SECRET_RE = re.compile(
    r"(?i)(api[_-]?key|secret|token|password|bearer\s+[A-Za-z0-9._\-]{16,}|sk-[A-Za-z0-9]{16,})"
)


def tiered_enabled(config: dict[str, Any] | None = None) -> bool:
    if config is None:
        from hermes_cli.config import load_config  # health: allow PLC0415 -- config imports tools at load
        try:
            config = load_config()
        except Exception:  # health: allow BLE001 -- config is optional here: load_on_disk_store() must never raise
            return False
    memory = config.get("memory") if isinstance(config, dict) else None
    tiered = memory.get("tiered") if isinstance(memory, dict) else None
    return bool(isinstance(tiered, dict) and tiered.get("enabled"))


def index_path(hermes_home: Path | None = None) -> Path:
    return (hermes_home or get_hermes_home()) / "memories" / "memory_index.sqlite3"


def _entry_id(target: str, content: str) -> str:
    return hashlib.sha256(f"{target}\0{content}".encode()).hexdigest()


def is_sensitive_memory(content: str) -> bool:
    return bool(content and (_SECRET_RE.search(content) or scan_for_threats(content, scope="strict")))


def _connect(db_path: Path) -> sqlite3.Connection:
    mkdir_under_hermes_home(db_path.parent)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS memory_index_entries (
            id TEXT PRIMARY KEY,
            target TEXT NOT NULL,
            content TEXT NOT NULL,
            tier TEXT NOT NULL CHECK(tier IN ('hot','warm','cold')),
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS memory_index_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        """
    )
    return conn


def _read_entries(home: Path, target: str) -> list[str]:
    path = home / "memories" / _TARGET_FILES[target]
    if not path.exists():
        return []
    entries = [e.strip() for e in path.read_text(encoding="utf-8-sig").split(ENTRY_DELIMITER) if e.strip()]
    return list(dict.fromkeys(entries))


def rebuild_index(*, hermes_home: Path | None = None) -> dict[str, Any]:
    """Sync index rows with the memory files. Sensitive entries are never stored; rows of deleted,
    edited or newly sensitive entries are purged. Tiers of unchanged entries are kept."""
    home = hermes_home or get_hermes_home()
    now = time.time()
    scanned = indexed = skipped = 0
    with _connect(index_path(home)) as conn:
        for target in _TARGET_FILES:
            keep: list[str] = []
            for entry in _read_entries(home, target):
                scanned += 1
                if is_sensitive_memory(entry):
                    skipped += 1
                    continue
                entry_id = _entry_id(target, entry)
                keep.append(entry_id)
                if conn.execute("SELECT 1 FROM memory_index_entries WHERE id = ?", (entry_id,)).fetchone():
                    continue
                conn.execute(
                    "INSERT INTO memory_index_entries (id, target, content, tier, created_at, updated_at) "
                    "VALUES (?, ?, ?, 'warm', ?, ?)",
                    (entry_id, target, entry, now, now),
                )
                indexed += 1
            marks = ",".join("?" for _ in keep)
            conn.execute(f"DELETE FROM memory_index_entries WHERE target = ? AND id NOT IN ({marks})",
                         (target, *keep))
        conn.execute("INSERT OR REPLACE INTO memory_index_meta(key, value) VALUES ('last_rebuild_at', ?)",
                     (str(now),))
    return {"scanned": scanned, "indexed": indexed, "skipped_sensitive": skipped,
            "db_path": str(index_path(home))}


def tier_ordered(target: str, entries: list[str], *, hermes_home: Path | None = None) -> list[str]:
    """``entries`` sorted hot, warm, cold (stable; newer index rows first inside a tier).
    Syncs the index first. Any index failure returns ``entries`` unchanged."""
    home = hermes_home or get_hermes_home()
    try:
        rebuild_index(hermes_home=home)
        with _connect(index_path(home)) as conn:
            order = {row["id"]: (_TIER_RANK[row["tier"]], -float(row["updated_at"]))
                     for row in conn.execute("SELECT id, tier, updated_at FROM memory_index_entries "
                                             "WHERE target = ?", (target,))}
    except (sqlite3.Error, OSError):
        return entries
    return sorted(entries, key=lambda entry: order.get(_entry_id(target, entry), (_TIER_RANK["warm"], 0.0)))


def dream_index(*, hermes_home: Path | None = None, apply: bool = False) -> dict[str, Any]:
    """Propose (or with ``apply`` store) tier changes by entry age. Never touches the memory files."""
    home = hermes_home or get_hermes_home()
    now = time.time()
    changes: list[dict[str, Any]] = []
    with _connect(index_path(home)) as conn:
        for row in conn.execute("SELECT id, tier, content, updated_at FROM memory_index_entries").fetchall():
            age_days = (now - float(row["updated_at"])) / 86400.0
            desired = "hot" if age_days <= _HOT_DAYS else "warm" if age_days <= _WARM_DAYS else "cold"
            if desired == row["tier"]:
                continue
            changes.append({"id": row["id"], "from": row["tier"], "to": desired,
                            "content_preview": row["content"][:120]})
            if apply:
                conn.execute("UPDATE memory_index_entries SET tier = ? WHERE id = ?", (desired, row["id"]))
        if apply:
            conn.execute("INSERT OR REPLACE INTO memory_index_meta(key, value) VALUES ('last_dream_at', ?)",
                         (str(now),))
    return {"apply": apply, "tier_changes": changes,
            "note": "Dreaming changes index tiers only; MEMORY.md and USER.md are never rewritten."}


def index_status(*, hermes_home: Path | None = None) -> dict[str, Any]:
    path = index_path(hermes_home)
    if not path.exists():
        return {"db_path": str(path), "exists": False, "counts": {}, "meta": {}}
    with _connect(path) as conn:
        counts = {f"{r['target']}:{r['tier']}": int(r["n"]) for r in conn.execute(
            "SELECT target, tier, COUNT(*) AS n FROM memory_index_entries GROUP BY target, tier")}
        meta = {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM memory_index_meta")}
    return {"db_path": str(path), "exists": True, "counts": counts, "meta": meta}
