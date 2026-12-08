#!/usr/bin/env python3
"""Check the anchors of each feature section in FORK_FEATURES.md.

For each section with a ``- decision:`` line that does not start with ``retired``:
each ``A <path>`` in ``- files:`` and each path in ``- tests:`` exists, and each
``a.b.c`` key in ``- config:`` is a flattened key of DEFAULT_CONFIG.
Exit 1 with ``MISS <section> <kind> <value>`` lines, else print ``FORK-FEATURES: OK``.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_KEY = re.compile(r"^[a-z_][a-z0-9_]*(\.[a-z0-9_]+)+$")


def parse_sections(text: str) -> list[dict]:
    sections: list[dict] = []
    current: dict | None = None
    for line in text.splitlines():
        if line.startswith("## "):
            current = {"name": line[3:].strip(), "fields": {}}
            sections.append(current)
            continue
        if current is None:
            continue
        m = re.match(r"^- (files|tests|config|decision):\s*(.*)$", line)
        if m and m.group(1) not in current["fields"]:
            current["fields"][m.group(1)] = m.group(2).strip()
    return [s for s in sections if "decision" in s["fields"]]


def _split(value: str) -> list[str]:
    return [t for t in re.split(r"[;,\s]+", value) if t]


def added_files(value: str) -> list[str]:
    return [p.strip() for kind, p in re.findall(r"(?:^|;)\s*([A-Z])\s+([^;]+)", value) if kind == "A"]


def test_paths(value: str) -> list[str]:
    if value.lower().startswith("none"):
        return []
    return _split(value)


def config_keys(value: str) -> list[str]:
    if value.lower().startswith("none"):
        return []
    value = re.sub(r"\([^)]*\)", " ", value)
    return [t for t in _split(value) if _KEY.match(t)]


def flatten(cfg: dict, prefix: str = "") -> set[str]:
    keys: set[str] = set()
    for k, v in cfg.items():
        key = f"{prefix}{k}"
        keys.add(key)
        if isinstance(v, dict):
            keys |= flatten(v, key + ".")
    return keys


def check(root: Path = ROOT) -> list[str]:
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from hermes_cli.config_defaults import DEFAULT_CONFIG

    known = flatten(DEFAULT_CONFIG)
    misses: list[str] = []
    for sec in parse_sections((root / "FORK_FEATURES.md").read_text(encoding="utf-8-sig")):
        f = sec["fields"]
        if f["decision"].startswith("retired"):
            continue
        name = sec["name"]
        for p in added_files(f.get("files", "")):
            if not (root / p).exists():
                misses.append(f"MISS {name} file {p}")
        for p in test_paths(f.get("tests", "")):
            if not (root / p).exists():
                misses.append(f"MISS {name} test {p}")
        for k in config_keys(f.get("config", "")):
            if k not in known:
                misses.append(f"MISS {name} config {k}")
    return misses


def main() -> int:
    misses = check()
    for line in misses:
        print(line)
    if misses:
        return 1
    print("FORK-FEATURES: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
