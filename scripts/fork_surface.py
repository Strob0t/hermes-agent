#!/usr/bin/env python3
"""Dump the runtime surface of Hermes; with --compare check a golden file.

Run from the repo root with an empty HERMES_HOME.
"""
import argparse
import importlib
import json
import os
import pkgutil
import sys

sys.path.insert(0, os.getcwd())
# tui_gateway rebinds sys.stdout to stderr on import
REAL_STDOUT = sys.stdout

SURFACES = ("tools", "toolsets", "slash_commands", "config_keys", "rpc_methods", "plugins")


def _tools():
    from tools import registry as r
    r.discover_builtin_tools()
    return sorted(r.registry.get_all_tool_names())


def _toolsets():
    try:
        import tools.toolsets as m
    except ImportError:
        import toolsets as m
    return {k: sorted(v.get("tools", [])) for k, v in m.TOOLSETS.items()}  # ty: ignore[missing-union-attribute]  # legacy flat module name has the same table


def _flat(d, p=""):
    out = []
    for k, v in d.items():
        kk = f"{p}.{k}" if p else str(k)
        if isinstance(v, dict) and v:
            out += _flat(v, kk)
        else:
            out.append(kk)
    return out


def _config_keys():
    from hermes_cli.config_defaults import DEFAULT_CONFIG
    return sorted(_flat(DEFAULT_CONFIG))


def _slash():
    from hermes_cli import commands as c
    return sorted(x.name for x in c.COMMAND_REGISTRY)


def _rpc():
    import tui_gateway.server as s
    for m in pkgutil.iter_modules(importlib.import_module("tui_gateway").__path__):
        if m.name.startswith("methods_") or m.name == "rpc_dispatch":
            try:
                importlib.import_module("tui_gateway." + m.name)
            except ImportError:
                continue
    return sorted(s._methods)


def _plugins():
    from hermes_cli import plugins as p
    p.discover_plugins(force=True)
    pm = p.get_plugin_manager()
    return sorted(str(x.get("key") or x.get("name")) for x in pm.list_plugins())


def dump():
    out = {
        "tools": _tools(),
        "toolsets": _toolsets(),
        "slash_commands": _slash(),
        "config_keys": _config_keys(),
        "rpc_methods": _rpc(),
        "plugins": _plugins(),
    }
    known = set(out["tools"])
    out["toolsets_unresolved"] = {
        k: sorted(t for t in v if t not in known)
        for k, v in out["toolsets"].items()
        if any(t not in known for t in v)
    }
    return out


def compare(cur, golden):
    lines = []
    for s in SURFACES:
        g = golden.get(s)
        if g is None:
            continue
        if isinstance(g, dict):
            for name in sorted(g):
                if name not in cur[s]:
                    lines.append(f"MISSING {s} {name}")
                else:
                    for t in sorted(set(g[name]) - set(cur[s][name])):
                        lines.append(f"MISSING {s} {name}.{t}")
        else:
            lines += [f"MISSING {s} {n}" for n in sorted(set(g) - set(cur[s]))]
    for ts in sorted(golden.get("toolsets", {})):
        for t in cur["toolsets_unresolved"].get(ts, []):
            lines.append(f"UNRESOLVED {ts} {t}")
    return lines


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--compare", metavar="GOLDEN")
    a = ap.parse_args()
    cur = dump()
    if not a.compare:
        print(json.dumps(cur, indent=1, sort_keys=True), file=REAL_STDOUT)
        return 0
    with open(a.compare, encoding="utf-8-sig") as f:
        golden = json.load(f)
    lines = compare(cur, golden)
    if lines:
        print("\n".join(lines), file=REAL_STDOUT)
        return 1
    print("FORK-SURFACE: OK", file=REAL_STDOUT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
