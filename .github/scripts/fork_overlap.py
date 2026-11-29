#!/usr/bin/env python3
"""Report where an upstream release overlaps a fork feature.

Reads FORK_FEATURES.md, takes the `A` paths and the keywords of every feature and
checks them against the upstream diff (base..target) and the release notes.
Prints one line per hit and `OVERLAP <n>` last. The exit code is always 0: the
caller decides what to do with the count.
"""

import argparse
import re
import subprocess
import sys

SECTION = re.compile(r"^##\s+(.*\S)\s*$")
FILES = re.compile(r"^-\s*files:\s*(.*)$")
KEYWORDS = re.compile(r"^-\s*keywords:\s*(.*)$")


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
    ).stdout
    return {line.strip() for line in out.splitlines() if line.strip()}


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
    print(f"OVERLAP {hits}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
