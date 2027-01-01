# Changelog

## 2.0.1 (2027-01-01)

Repositories can use `Abaniumbay/quality-gate@latest`, a branch that moves to each release once its
checks pass, instead of naming a version. Release tags stay and are never moved. The checks do not
change.

## 2.0.0 (2027-01-01)

**Breaking:** complexity no longer fails the gate. A function above a limit, or one that got worse, is
still listed in the report and the log, but the check passes. To keep the old behaviour, set
`blocking = true` under `[complexity]` in `quality/config.toml`. Turning it off again is reported as
a loosened configuration, like a raised limit. Coverage, architecture and suppressions still fail the
gate, and existing configuration files stay valid.

## 1.2.1 (2026-12-30)

Complexity pairs the closest functions in the whole file first. Paired in file order, a new function
took the counterpart of the one beside it, every later function shifted by one, and an unchanged long
function was compared with a short one and reported as worse.

## 1.2.0 (2026-12-30)

Complexity pairs functions that share a name, such as anonymous functions, with the one nearest
where it stood at the base. Paired in order, removing one such function earlier in a file compared
every later one with a different function, and a long function that did not get worse was reported
as worse.

## 1.1.0 (2026-12-29)

The action's `baseline-workflow` input reads the baseline from another workflow's push runs.

## 1.0.0 (2026-12-29)

First release: the complexity, coverage, architecture and suppressions checks, the version 1 report,
the coverage baseline and the GitHub Action.
