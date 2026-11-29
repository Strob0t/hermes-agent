# FORK_FEATURES (probe)

Probe branch: only the rules and 1 dummy feature.

## Rules

- Overlap: the upstream diff between the merge base and the release changes or adds a file that a fork feature added (`A` path), or a release note of a new release contains a keyword of a fork feature (case-insensitive, whole words).
- Resolution: if upstream gives the same function, keep the upstream implementation and keep only a small fork addition for what upstream does not do; remove the fork code and adapt its tests. Else keep the fork implementation. Write the decision into the `decision:` line of the feature.
- Only `A` paths and keywords count. Shared files (`M`) are covered by the merge itself and by the tests.

## Probe only feature
- purpose: Dummy fork feature for the sync workflow probe.
- files: A probe/only_in_fork.txt
- keywords: zzprobezz
- decision: fork (probe)
