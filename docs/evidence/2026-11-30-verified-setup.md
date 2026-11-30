# Verified attachment and direct upgrade

2026-11-30. Product revision `67d17e31e68896c68b676ece3f2ac6dd710ca7c4` on top of the managed dataset cleanup at `82339b4`. Related issues are #210 through #216.

## Installed replay

A fresh runner installed the wheel with SHA-256 `5e1ff29131c4cd728830b3a5037b2c814c6de874048c00eda984c220d3ca4ea0`. Its archived artifact ID was `1adada7ad3994c0ccb9cc1ff7c365757d32fa0502f0be8405e7c28b28af753b5`. Receipt `7cd428b99ed80a07122c4f1ed23bf974.json` recorded the product revision above and zero exit and transport statuses. The replay ran outside the checkout against the seeded CVAT, MinIO and two shared cache folders.

| Case | Observed result |
| --- | --- |
| New user, wrong password | Setup exited unsuccessfully and the personal file remained absent. |
| New user, working credentials | Setup wrote a mode-0600 version 2 file with the selected global file and verified login/password. |
| Mixed v0.1 layout | The private backup matched the original bytes. The legacy image survived. The global YAML stayed byte-for-byte identical. |
| CLI and public Python fetch | Both drafts selected the team's `retail-shelves` destination despite a conflicting historical personal destination and retired environment variables. Both roots contained image files. The seeded tasks were in progress, so the completed partition was empty. |
| One unavailable root | Setup succeeded using the other root. |
| Both roots unavailable | Setup failed and left the selected personal file absent. Restoring the folders allowed a successful retry. |
| Authenticated empty workspace | Setup succeeded with zero projects. |

To repeat, follow the seeded session guide and run the checked-in replay using the installed interpreter in the session. The script uses temporary per-run files, creates its own empty organization and removes it after the check.

```bash
session() { uv run --locked python -m tests.integration.lifecycle "$@"; }
session up
session run -- tee replay-installed.py < tests/integration/replay_installed.py > /dev/null
session run -- python replay-installed.py
session stop
```

## Automated checks

The direct-upgrade tests exercise representative release layouts parameterized over the 40 tags from v0.1.0 through v0.24.0. Cases for changed and unknown servers, cancellation, syntactically invalid files, future schemas, a global file supplied as personal, read-only files and concurrent edits exercise the same setup entry point or its storage transaction. The live wheel replay uses the mixed v0.1 layout. The subsequent v0.25.0 tag has the same personal layout as v0.24.0. Only the package version changed in the tagged product source.

| Check | Result |
| --- | --- |
| Lock, Ruff lint and formatting, import contracts, mypy, Vulture, deptry | Passed. All 11 import contracts held. |
| Source distribution and wheel | Both built in a fresh temporary directory. The wheel smoke checks passed on Python 3.12.13 and 3.13.14. |
| Affected and full testmon runs | Both passed 3,569 tests using four workers. |
| Randomized offline property suite | Passed 3,569 tests with the explore profile and eight workers. |
| Advisory branch mutation, eight functions against local main | 241 mutants, 176 killed, 57 survived and 8 unrun within the advisory budget. The comparison includes changes from the prerequisite branch. |
| Standalone live integration suite | All 44 tests passed against an isolated live stack. |
| Clean-tip acceptance with eight workers | All 3,613 tests passed with 95.89% coverage against the 90% threshold. The initial and final clean-worktree checks passed. |

The clean-tip command was `CVETA2_TEST_WORKERS=8 uv run --locked task acceptance`. It ran static checks, built both distributions, ran randomized properties, checked integration infrastructure and collected coverage across the offline and live tests.
