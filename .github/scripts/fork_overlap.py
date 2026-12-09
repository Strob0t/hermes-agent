#!/usr/bin/env python3
"""Report where an upstream release overlaps a fork feature.

Reads FORK_FEATURES.md, takes the `A` paths and the keywords of every feature and
checks them against the upstream diff (base..target) and the release notes.
It also counts new explicit registries in the diff and commit subjects that name one
(an explicit list does not pick up fork modules by itself). Prints one line per hit and `OVERLAP <n>` last. The exit code is always 0: the
caller decides what to do with the count.
"""

import argparse
import re
import subprocess
import sys
from typing import Any

SECTION = re.compile(r"^##\s+(.*\S)\s*$")
FILES = re.compile(r"^-\s*files:\s*(.*)$")
KEYWORDS = re.compile(r"^-\s*keywords:\s*(.*)$")
ASSIGN = re.compile(r"^([A-Za-z_]\w*)\s*(?::[^=]*)?=\s*(?:(?:frozenset|set|tuple|list|dict)\s*\(\s*)?[\(\[\{]")
REGISTRY_SUFFIXES = ("_MODULES", "_REGISTRY", "_ALLOWLIST")
DOTTED = re.compile(r"""["']([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+)["']""")
SUBJECT_WORDS = ("explicit list", "replaces the")
MIN_DOTTED = 3


def parse_features(path):
    """-> [(name, [added path, ...], [keyword, ...])] in file order."""
    features = []
    name = None
    added, keywords = [], []

    def flush():
        if name is not None and (added or keywords):
            features.append((name, added, keywords))

    with open(path, encoding="utf-8") as handle:
        for line in handle:
            line = line.rstrip("\n")
            match = SECTION.match(line)
            if match:
                flush()
                name = match.group(1)
                added, keywords = [], []
                continue
            if name is None:
                continue
            match = FILES.match(line)
            if match:
                for entry in match.group(1).split(";"):
                    parts = entry.strip().split(None, 1)
                    # only "A <path>" counts; M paths are covered by the merge itself
                    if len(parts) == 2 and parts[0] == "A":
                        added.append(parts[1].strip().strip("`"))
                continue
            match = KEYWORDS.match(line)
            if match:
                for word in match.group(1).split(","):
                    word = word.strip().strip("`")
                    if word and word.lower() != "none":
                        keywords.append(word)
    flush()
    return features


def changed_files(base, target):
    out = subprocess.run(
        ["git", "diff", "--name-only", f"{base}", f"{target}"],
        capture_output=True,
        text=True,
        check=True,
        timeout=300,
    ).stdout
    return {line.strip() for line in out.splitlines() if line.strip()}


def registry_hits_in_diff(diff_text):
    """-> [(file, name)] for module-level collection assignments the diff adds or fills."""
    hits = []
    path = None
    current: list[Any] | None = None  # [name, assignment line added, added dotted entries]

    def close():
        if current and (
            (current[1] and current[0].endswith(REGISTRY_SUFFIXES)) or current[2] >= MIN_DOTTED
        ):
            hits.append((path, current[0]))

    for line in diff_text.splitlines():
        if line.startswith("diff --git "):
            close()
            path, current = None, None
            continue
        if line.startswith("+++ "):
            path = line[6:] if line.startswith("+++ b/") else None
            continue
        if line.startswith(("--- ", "@@")) or path is None:
            continue
        if not line or line[0] not in " +":
            continue
        added, text = line[0] == "+", line[1:]
        match = ASSIGN.match(text)
        if match:
            close()
            current = [match.group(1), added, 0]
            text = text[match.end():]
        elif current and text[:1] not in ("", " ", "\t", ")", "]", "}", "#"):
            close()
            current = None
            continue
        if current and added:
            current[2] += len(DOTTED.findall(text))
    close()
    return hits


def registry_hits(base, target):
    diff = subprocess.run(
        ["git", "diff", "-U100000", base, target, "--", "*.py"],
        capture_output=True,
        text=True,
        check=True,
        timeout=300,
    ).stdout
    return registry_hits_in_diff(diff)


def registry_commits(base, target):
    out = subprocess.run(
        ["git", "log", "--format=%H%x09%s", f"{base}..{target}"],
        capture_output=True,
        text=True,
        check=True,
        timeout=300,
    ).stdout
    commits = []
    for line in out.splitlines():
        sha, _, subject = line.partition("\t")
        if any(word in subject.lower() for word in SUBJECT_WORDS):
            commits.append((sha[:10], subject))
    return commits


def read_notes(path):
    if not path:
        return ""
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            return handle.read()
    except OSError:
        return ""


def keyword_in(notes_lower, keyword):
    return re.search(r"(?<!\w)" + re.escape(keyword.lower()) + r"(?!\w)", notes_lower) is not None


def main(argv=None):
    parser = argparse.ArgumentParser(description="fork feature overlap check")
    parser.add_argument("--features", required=True)
    parser.add_argument("--base", required=True)
    parser.add_argument("--target", required=True)
    parser.add_argument("--notes", default="")
    args = parser.parse_args(argv)

    features = parse_features(args.features)
    changed = changed_files(args.base, args.target)
    notes_lower = read_notes(args.notes).lower()

    hits = 0
    for name, added, keywords in features:
        for path in added:
            if path in changed:
                print(f"HIT {name} file {path}")
                hits += 1
        for keyword in keywords:
            if notes_lower and keyword_in(notes_lower, keyword):
                print(f"HIT {name} keyword {keyword}")
                hits += 1
    for path, name in registry_hits(args.base, args.target):
        print(f"HIT registry {path}:{name}")
        hits += 1
    for sha, subject in registry_commits(args.base, args.target):
        print(f"HIT registry commit {sha} {subject}")
        hits += 1
    print(f"OVERLAP {hits}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
