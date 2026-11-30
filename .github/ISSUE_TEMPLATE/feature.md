---
name: Feature task
about: Define a cveta2 feature and its acceptance criteria.
labels: enhancement
---

<!-- Skills: /to-tickets for the issue brief and dependencies, /triage for incoming requests, /implement for delivery, /pr for the pull request. Repository tracker conventions: docs/agents/issue-tracker.md. -->

## Position in a multi-issue workflow

<!-- Child: use the handoff fields. Parent: use the diagram. Standalone: omit this section. -->

- **Parent** — [#issue]
- **Blocked by** — [#issue and the prerequisite it supplies]
- **Delivers** — [command, artifact, or decision]
- **Blocks** — [#issue consuming the deliverable]
- **Verify the handoff** — [acceptance criterion and replay command or fixture]

```mermaid
flowchart LR
    A["#A · shared prerequisite"] --> B["#B · first deliverable"]
    A --> C["#C · independent deliverable"]
    B --> D["#D · verify combined workflow"]
    C --> D
```

## Feature

[CVAT, dataset, CLI, or Python workflow affected and the change needed.]

**Baseline** — [revision, invocation, observed result]

**Decision** — [affected ADR and rationale, if the feature changes a recorded rule]

## Acceptance criteria

- [ ] Given [input or stored state], [command or public call] produces [observable result].
- [ ] [Feature-specific failure, recovery, or compatibility outcome, if applicable.]

**Review focus** — [fixture or assertion that exposes a plausible implementation mistake]

### Taskfile checks

Clean-tip acceptance with automatic worker selection uses `CVETA2_TEST_WORKERS=auto uv run --locked task acceptance`. [Taskfile.yml](https://github.com/BuckanovNikita/cveta2/blob/main/Taskfile.yml)

**Clean-tip acceptance**

- [ ] Before checks, `test -z "$(git status --porcelain --untracked-files=all)"` confirms a clean tip.
- [ ] `uv lock --check`
- [ ] `uv run --locked ruff check .`
- [ ] `uv run --locked ruff format --check .`
- [ ] `uv run --locked lint-imports`
- [ ] `uv run --locked mypy .`
- [ ] `uv run --locked vulture`
- [ ] `uv run --locked deptry .`
- [ ] Build the source distribution and wheel in a fresh temporary directory.

  ```bash
  (
    set -eu
    scratch=$(mktemp -d "${TMPDIR:-/tmp}/cveta2-build.XXXXXX")
    trap 'rm -rf -- "$scratch"' EXIT
    uv build --out-dir "$scratch"
  )
  ```
- [ ] `HYPOTHESIS_PROFILE=explore uv run --locked pytest --ignore=tests/integration -p no:randomly -n "${CVETA2_TEST_WORKERS:-auto}" --dist loadgroup`
- [ ] `uv run --locked python -m tests.integration.lifecycle check` — exit 0 available, 3 unavailable, 1 error
- [ ] `CVETA2_TASK_VERIFICATION=1 uv run --locked pytest --cov -n "${CVETA2_TEST_WORKERS:-auto}" --dist loadgroup`
- [ ] After coverage, `test -z "$(git status --porcelain --untracked-files=all)"` confirms the run left the tip clean.

**Unit tests**

- [ ] `testmon_env=$(uv run --locked python scripts/testmon_environment.py)`
- [ ] `uv run --locked pytest --testmon --testmon-env="$testmon_env" --ignore=tests/integration -n "${CVETA2_TEST_WORKERS:-auto}" --dist loadgroup`
- [ ] `uv run --locked pytest --testmon-noselect --testmon-env="$testmon_env" --ignore=tests/integration -n "${CVETA2_TEST_WORKERS:-auto}" --dist loadgroup`

**Wheel, integration, and advisory mutation checks**

- [ ] `bash scripts/check_wheel.sh`
- [ ] After a successful preflight, `CVETA2_TASK_VERIFICATION=1 uv run --locked pytest tests/integration -n "${CVETA2_TEST_WORKERS:-auto}" --dist loadgroup`
- [ ] `uv run --locked python scripts/mutation.py` — for branch changes, append `--base main`

**Optional Ruff fixes before staging**

- [ ] `uv run --locked ruff check --fix --no-unsafe-fixes .`
- [ ] `uv run --locked ruff format .`

**Implementing agent** — After implementation and linting, post a comment on this GitHub issue with a **Linter exclusions** table. Use the columns **Linter**, **Rule or check**, **Location and affected scope**, **Suppression or setting**, and **Reason**. Include one row per exclusion added or changed by this work, including inline suppressions, configuration entries, and command-line overrides. If none were added or changed, comment “Linter exclusions: none.”
