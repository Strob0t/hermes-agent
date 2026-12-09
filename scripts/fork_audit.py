#!/usr/bin/env python3
"""Compare an old fork state with a new one after an upstream sync (M3)."""
import argparse
import collections
import os
import re
import subprocess
import sys
import tempfile


def _wopen(out, name):
    path = os.path.join(out, name)
    return open(path, "w", encoding="utf-8")


def git(*args, cwd=None, check=True):
    r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8-sig", errors="replace", check=False, timeout=600)
    if check and r.returncode:
        raise RuntimeError(f"git {' '.join(args)}: {r.stderr.strip()}")
    return r.stdout


def keep(line):
    s = line.strip()
    return len(s) >= 12 and re.search(r"[A-Za-z0-9]", s) is not None


def read_tree(wt):
    files = {}
    by_line = collections.defaultdict(set)
    for f in git("ls-files", cwd=wt).splitlines():
        try:
            text = open(os.path.join(wt, f), encoding="utf-8-sig", errors="replace").read()
        except OSError:
            continue
        ls = {x.strip() for x in text.splitlines()}
        files[f] = ls
        for x in ls:
            by_line[x].add(f)
    return files, by_line


def delta_added(up_old, old):
    added, cur = {}, None
    for ln in git("diff", "-U0", "--no-renames", up_old, old).splitlines():
        if ln.startswith("+++ "):
            cur = ln[6:] if ln.startswith("+++ b/") else None
        elif ln.startswith("+") and cur and keep(ln[1:]):
            added.setdefault(cur, []).append(ln[1:].strip())
    return added


def line_survival(args, wt_new, out):
    files, by_line = read_tree(wt_new)
    rows = []
    for f, ls in delta_added(args.upstream_old, args.old).items():
        for ln in ls:
            if ln in files.get(f, ()):
                v = "kept"
            elif ln in by_line:
                v = "moved"
            else:
                v = "missing"
            rows.append((f, ln, v))
    with _wopen(out, "lines.tsv") as o:
        o.write("file\tline\tverdict\n")
        for f, ln, v in rows:
            o.write(f"{f}\t{ln.replace(chr(9), ' ')}\t{v}\n")
    cnt = collections.Counter(r[2] for r in rows)
    miss = collections.Counter(r[0] for r in rows if r[2] == "missing")
    with _wopen(out, "lines-summary.txt") as o:
        o.write(f"total={len(rows)}\nkept={cnt['kept']}\nmoved={cnt['moved']}\nmissing={cnt['missing']}\n")
        o.write("missing per file:\n")
        for f, n in sorted(miss.items(), key=lambda x: (-x[1], x[0])):
            o.write(f"{n}\t{f}\n")
    return cnt["missing"]


def run_surface(wt, home):
    env = dict(os.environ, HERMES_HOME=home, PYTHONPATH=wt)
    r = subprocess.run([sys.executable, os.path.join(wt, "scripts/fork_surface.py")], cwd=wt,
                       env=env, capture_output=True, text=True, encoding="utf-8-sig", errors="replace", check=False, timeout=600)
    if r.returncode:
        raise RuntimeError(f"fork_surface.py failed: {r.stderr.strip()[-300:]}")
    return surface_entries(r.stdout)


def surface_entries(text):
    """Entries of a fork_surface dump. ``toolsets_unresolved`` is a diagnostic: it prints as
    an open dict while a toolset lists a missing tool and as ``{}`` once none does, so it is
    never an entry that can be lost."""
    entries = set()
    skipping = False
    for ln in text.splitlines():
        if skipping:
            skipping = ln.rstrip(",") != "}"
            continue
        p = ln.split(None, 1)
        if p and p[0] == '"toolsets_unresolved":':
            skipping = p[-1].strip() == "{"
        elif len(p) == 2:
            entries.add((p[0], p[1].strip()))
    return entries


def decided(wt_new, name):
    path = os.path.join(wt_new, "FORK_FEATURES.md")
    if not os.path.exists(path):
        return False
    text = open(path, encoding="utf-8-sig", errors="replace").read()
    for sec in re.split(r"(?m)^#+ ", text):
        m = re.search(r"(?m)^\s*- decision:\s*(\S.*)$", sec)
        if m and re.match(r"(retired|upstream)", m.group(1).strip()) and name in sec:
            return True
    return False


def surface(wt_old, wt_new, out):
    """Return the count of LOST entries without a recorded decision."""
    path = os.path.join(out, "surface.txt")
    if not all(os.path.exists(os.path.join(w, "scripts/fork_surface.py")) for w in (wt_old, wt_new)):
        open(path, "w", encoding="utf-8").write("surface: not available\n")
        return 0, 0
    home = tempfile.mkdtemp(prefix="home-", dir=out)
    lines, lost, bad = [], 0, 0
    try:
        gone = sorted(run_surface(wt_old, home) - run_surface(wt_new, home))
    except RuntimeError as e:
        open(path, "w", encoding="utf-8").write(f"surface: failed: {e}\n")
        return 1, 1
    for s, n in gone:
        ok = decided(wt_new, n)
        lines.append(f"LOST {s} {n}" + (" ok" if ok else ""))
        lost += 1
        bad += not ok
    open(path, "w", encoding="utf-8").write("\n".join(lines) + ("\n" if lines else "surface: no lost entries\n"))
    return lost, bad


def stat_nums(text):
    m = {k: 0 for k in ("f", "i", "d")}
    for pat, k in ((r"(\d+) files? changed", "f"), (r"(\d+) insertion", "i"), (r"(\d+) deletion", "d")):
        g = re.search(pat, text)
        m[k] = int(g.group(1)) if g else 0
    return f"{m['f']}/{m['i']}/{m['d']}"


def main():
    ap = argparse.ArgumentParser()
    for a in ("old", "new", "upstream-old", "upstream-new", "out"):
        ap.add_argument("--" + a, required=True)
    args = ap.parse_args()
    out = os.path.abspath(args.out)
    os.makedirs(out, exist_ok=True)
    wt_old, wt_new = os.path.join(out, "wt-old"), os.path.join(out, "wt-new")
    for wt, rev in ((wt_old, args.old), (wt_new, args.new)):
        git("worktree", "add", "--detach", wt, rev)
    try:
        lost, bad = surface(wt_old, wt_new, out)
        missing = line_survival(args, wt_new, out)
        rd = subprocess.run(["git", "range-diff", f"{args.upstream_old}..{args.old}",
                             f"{args.upstream_new}..{args.new}"], capture_output=True, text=True, encoding="utf-8-sig", errors="replace", check=False, timeout=600)
        with _wopen(out, "range-diff.txt") as o:
            o.write(rd.stdout if rd.returncode == 0 else f"range-diff skipped: {rd.stderr.strip()}\n")
        full = git("diff", "--shortstat", args.upstream_new, args.new)
        mod = git("diff", "--shortstat", "--diff-filter=CDMR", args.upstream_new, args.new)
        with _wopen(out, "delta.txt") as o:
            o.write(f"all: {full.strip()}\nmodifying: {mod.strip()}\n")
    finally:
        for wt in (wt_old, wt_new):
            git("worktree", "remove", "--force", wt, check=False)
    line = (f"FORK-AUDIT: lost_surface={lost} missing_lines={missing} "
            f"delta={stat_nums(full)} modifying={stat_nums(mod)}")
    _wopen(out, "summary.txt").write(line + "\n")
    print(line)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
