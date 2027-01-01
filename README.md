# quality-gate

One quality report for a change. `quality-gate` compares a branch with its base and writes
`quality-report.json` with four checks:

| Check | Reports a change that… |
| --- | --- |
| `complexity` | adds a function above a limit (cyclomatic complexity, lines of code, parameters), or makes a function that is already above one worse. Reported only, unless the repository sets `blocking = true` |
| `coverage` | adds production lines that its tests do not run, below the changed-line limit, or lets a suite's total coverage fall under both the minimum and the base branch |
| `architecture` | breaks one of the repository's own dependency rules |
| `suppressions` | silences a check instead of meeting it: a lint, type, coverage or complexity suppression, a wider exclusion in a tool's configuration, or a looser quality configuration |

Coverage, architecture and suppressions fail the gate. Complexity does not by default: its violations
are listed in the report and the log, and the check passes.

The checks are a ratchet: old code that already breaks a limit can be changed as long as it does
not get worse, so a repository can adopt the gate without first rewriting what it has.

It reads every language [lizard](https://github.com/terryyin/lizard) reads (TypeScript, TSX,
JavaScript, Python, C#, Dart, Go, Java, Kotlin, Swift, C and C++, Rust and more), coverage from
LCOV and Cobertura XML, and architecture results from the tool that fits the repository.

## Use it in GitHub Actions

Run the tests with coverage first, then the action. Check out the full history, so the base branch
is there to compare with.

```yaml
permissions:
  contents: read
  actions: read # to find the base branch's coverage baseline

jobs:
  quality:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
        with:
          fetch-depth: 0
      - run: npm ci && npm test -- --coverage # writes coverage/lcov.info
      - uses: Abaniumbay/quality-gate@latest
```

`latest` is the newest release. It moves by itself when a release is tagged and its checks pass, so a
repository follows the shared rules without a change of its own. To stay on one version instead, name
its tag (or its commit), such as `Abaniumbay/quality-gate@v2.0.0`: tags are never moved.

The action:

1. installs the tool (Python 3.12 by default, isolated from the job's own Python);
2. on a pull request, downloads the newest `quality-baseline` artifact from a successful push run of
   the same workflow on the base branch, for the total-coverage comparison;
3. judges the change against the pull request's base branch (`origin/<base>`), or `base` in the
   configuration;
4. uploads `quality-report.json` as the `quality-report` artifact, also when a check failed;
5. on a push to the default branch, writes and uploads the `quality-baseline` artifact for later
   pull requests;
6. fails the step when a check failed or could not be judged.

| Input | Default | Meaning |
| --- | --- | --- |
| `base` | the pull request's base branch | the branch or commit to compare with |
| `config` | `quality/config.toml` | the configuration file |
| `output` | `quality-report.json` | where the report is written |
| `without-coverage` | | coverage suites whose tests this run skipped, separated by spaces |
| `baseline-artifact` | `quality-baseline` | the baseline artifact's name; empty turns the total comparison off |
| `baseline-workflow` | this workflow | the workflow file whose push runs carry the baseline, when another workflow runs on the default branch |
| `report-artifact` | `quality-report` | the report artifact's name; empty skips the upload |
| `fail-on-violations` | `true` | `false` keeps the step green when a check fails, for a reader that judges the report itself; a check that cannot be judged still fails the step |
| `python-version` | `3.12` | the Python the tool runs on |

The output `status` is `pass`, `fail` or `error`.

## Run it anywhere else

```sh
pip install "git+https://github.com/Abaniumbay/quality-gate@latest"
quality-gate run --base origin/main                      # writes quality-report.json
quality-gate run --only complexity --only suppressions   # no coverage report needed
quality-gate baseline                                    # on the base branch: writes quality-baseline.json
quality-gate run --baseline quality-baseline.json
quality-gate check-config
```

Exit status: `0` every check passes (also when complexity only reports violations), `1` a check
failed, `2` something could not be judged (an invalid configuration, a missing coverage report, an
unknown base). With `2` the report is still written when the configuration could be read: the check
that could not be judged fails, and its summary says why.

## Configuration

`quality/config.toml`. Unknown keys are errors, so a misspelt setting never means "no limit".

```toml
version = 1
base = "origin/main"            # used when neither --base nor a pull request names one

[limits]
cyclomatic-complexity = 15      # per function
function-lines = 80             # non-comment lines of code per function
parameters = 6                  # per function
changed-line-coverage = 80      # percent of the change's production lines that tests run
total-coverage = 80             # optional: a suite's total at or above this always passes
total-coverage-drop = 0         # optional: points a total under the minimum may fall below the base branch

[complexity]
exclude = ["vendor/**", "**/*.g.dart"]
blocking = false                # optional: true makes a complexity violation fail the gate

# One table per test run whose coverage is judged on its own, such as a backend and a frontend.
[[coverage]]
name = "backend"
report = "coverage/backend.cobertura.xml"   # a path, a glob, or a list of them (merged)
format = "auto"                 # auto, lcov or cobertura
prefix = "backend"              # the folder relative paths in the report start from, when not the root
include = ["backend/src/**"]    # the suite's production files
exclude = ["**/Migrations/**", "**/*.g.cs"]
unreported = "uncovered"        # or "ignore": what a changed file no report mentions counts as

[[coverage]]
name = "frontend"
report = "frontend/coverage/lcov.info"
include = ["frontend/src/**"]
exclude = ["**/*.test.*", "**/__tests__/**", "**/*.d.ts"]

# The repository's own dependency rules, in whatever tool fits it.
[[architecture]]
name = "frontend layers"
command = ["npx", "depcruise", "--config", ".dependency-cruiser.cjs", "--output-type", "json", "frontend/src"]
format = "dependency-cruiser"

[[architecture]]
name = "backend layers"
report = "artifacts/architecture.trx"       # a report a test job wrote
format = "trx"
file = "backend/tests/Architecture/LayerTests.cs"

[suppressions]
markers = ["quality:skip"]      # extra regular expressions to treat as suppressions

[[suppressions.watch]]          # extra tool configuration to watch
path = "tools/lint.json"
keys = ["skip"]                 # dotted keys in JSON, JSONC, TOML, YAML or INI files
# pattern = "skip"              # or: a regular expression on the file's added lines

[[suppressions.allow]]          # what a person accepted, with the reason
path = "src/generated/**"
reason = "Generated by the API client generator."

[[suppressions.allow]]
path = "src/legacy/client.ts"
markers = ["ts-expect-error"]   # only these; every marker when absent ("config" covers watched files)
reason = "The library's types are fixed in its next release."
```

Globs: `*` stays inside one folder, `**` spans any number of folders, `{a,b}` offers alternatives,
and a pattern without a `/` matches a name in any folder.

### Architecture formats

| `format` | Reads | A violation is |
| --- | --- | --- |
| `exit-code` | a command | the command failing; its last output lines are the message (needs `file`) |
| `lines` | a command or a report | each line `path:line: message` or `path: message` |
| `dependency-cruiser` | `depcruise --output-type json` | each violation of severity `error` |
| `import-linter` | `lint-imports` text output | each broken import chain, at the importing module |
| `junit`, `trx` | a test report | each failed test (needs `file`) |

A custom scanner fits in with `lines`. The whole repository is judged, not only the change: a broken
rule stays broken until it is fixed or the repository's own tool allows it.

## The rules exactly

- **The change** is the merge base of the base ref and `HEAD`, compared with `HEAD`. Later commits on
  the base branch are not part of it, and neither are uncommitted files. Renames are followed.
- **Complexity** measures every changed file lizard reads that is not excluded, at `HEAD` and at the
  base. A function counts when the change touches its lines (a deletion touches the line after
  it). A metric is a violation when it is above its limit and the function is new, or its
  counterpart at the base had a lower value. A function's counterpart is the one in the same file
  (the base path of a renamed file) with the same signature, else the next unmatched one with the
  same name, in source order. Violations are listed and the check passes, unless `[complexity]` sets
  `blocking = true`. A file that cannot be judged still fails the gate.
- **Changed-line coverage**, per suite: of the lines the change adds to the suite's production files,
  the share that ran. Lines the report does not instrument (comments, declarations) do not count.
  A changed production file that no report mentions was never loaded by a test: its added lines
  inside functions count as uncovered, unless the suite sets `unreported = "ignore"`. Reports name
  files absolutely (often from another machine), relative to the test folder or to a `<source>`;
  the first candidate that is a tracked file wins, trying shorter suffixes last.
- **Total coverage**, per suite, over its production files: passes at or above `total-coverage`;
  below it, it may not fall more than `total-coverage-drop` points under the baseline. Without a
  baseline the total is only reported.
- **Suppressions** are judged on added lines only. A marker of the same kind that the change removes
  from the same file pairs off with an added one, so moving or reformatting a line is not new.
  Markers inside documents (`*.md`, `*.rst`, `*.txt`, …) are prose, not suppressions. Watched tool
  configuration (coverage `omit` and `exclude`, lint `ignores` and rules, `NoWarn`, `.editorconfig`
  severities, coverage flags in workflows and package scripts, and more, see
  [`suppressions.py`](src/quality_gate/checks/suppressions.py)) is reported when a key gains or
  changes an entry, or an added line matches the file's pattern.
- **The configuration** is judged too: a raised limit, a new exclusion, allowance or base, a removed
  suite, rule, marker or watch, or `blocking` turned off is a violation. A suppression a change needs
  is accepted by a person adding it to `[[suppressions.allow]]` on the base branch, so a change can
  never accept its own.

## Report format

```json
{
  "version": 1,
  "checks": [
    { "id": "complexity", "title": "Complexity", "status": "pass", "summary": "…", "violations": [] },
    {
      "id": "coverage", "title": "Coverage", "status": "fail", "summary": "…",
      "violations": [{ "file": "src/a.ts", "line": 12, "message": "Changed line not run by any test (app): …" }]
    }
  ]
}
```

Every object is strict: a check has exactly `id`, `title`, `status` (`pass` or `fail`), `summary` and
`violations`. A check that passes can still list violations, when it only reports them. A violation
has `file` (repository-relative, no `.` or `..` segments, no backslash), an optional positive `line`,
and `message`. At most 50 checks and 200 violations per check (the
summary says when more were cut); `title` up to 200 characters, `summary` and `message` up to
1,000, `file` up to 512.

## Releasing

Raise the version in `pyproject.toml` and `src/quality_gate/__init__.py`, add it to `CHANGELOG.md`, and
tag the commit on `main` as `vX.Y.Z`. The [`Latest` workflow](.github/workflows/latest.yml) runs the
checks on the tag and then moves the `latest` branch to it. This reaches every repository that does not
pin a version, so a change that can fail more changes than before needs care.

To take a bad release back everywhere, run the same workflow on the version before it:
`gh workflow run latest.yml --ref vX.Y.Z` (2.0.1 or later).

## Contributing

This repository is maintained by its owners only: issues and pull requests are open to
collaborators. You are welcome to use it, fork it and read it under the [MIT License](LICENSE).
