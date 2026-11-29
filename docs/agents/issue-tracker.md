# Issues and pull requests

Track work in GitHub repository `BuckanovNikita/cveta2`. Search open and closed issues before filing. Imported issues retain their `SIP-NN` identifiers for lookup. Reference new work by GitHub issue number. Read the body, comments and related blockers or PRs when taking an issue. For migration history, follow the snapshot reference on the imported issue.

## Triage

| Role | GitHub state |
| --- | --- |
| `needs-triage` | `stage: Triage` (also the queue for an unlabeled report) |
| `needs-info` | `stage: Backlog` |
| `ready-for-agent` | `stage: Todo` |
| `ready-for-human` | `stage: Triage` and `ready-for-human` |
| `wontfix` | Close as not planned |

Apply one stage label to each open issue. Remove `ready-for-human` when readiness changes. The category labels are `bug` and `enhancement`. Triage skips issues in progress or in review, closed issues, and wayfinder maps and their children.

Use native sub-issue and blocked-by relations where available. Otherwise record the qualified issue URL for blockers and cross-reference both bodies for parent/child relations. Work is unblocked when every blocker is closed. Record decisions and evidence in comments. On closure, explain the outcome, close finished work as completed, and close rejections or duplicates as not planned. Identify the canonical issue for duplicates.

## Pull requests

Changes reach `main` through a PR. Reference each included issue in the body. Use `Closes #123` for completed local work or `Closes owner/repo#123` across repositories. Verify acceptance after merge and close manually if the target branch or automation leaves the issue open.

## Wayfinding

A map is an issue titled `Map: <effort>` at `stage: In Progress`. Its body holds Notes, Decisions-so-far and Fog. Each child starts at `stage: Todo` with a first body line of `Type: research`, `Type: prototype`, `Type: grilling` or `Type: task`.

1. From the map's open Todo children, choose the lowest issue number with no assignee or open blocker.
2. As the session's first write, assign yourself and set `stage: In Progress`.
3. Comment the answer, close the child as completed, then add its finding and issue reference to the map's Decisions-so-far.
