# Issue tracker: GitHub Issues

Issues and specs for this repo live in [GitHub Issues](https://github.com/BuckanovNikita/cveta2/issues). Search open and closed issues before creating one. Imported issues retain their original `SIP-NN` identifiers for search; use GitHub issue numbers and URLs for new references.

## Conventions

- **Create an issue**: Use a title and description. Apply one stage label from [triage-labels.md](triage-labels.md).
- **Read an issue**: Read its body and comments. Follow links to blockers, parent issues, PRs, and the migration snapshot when historical detail is needed.
- **List issues**: Filter by one `stage: ...` label for open workflow stages. Include closed issues when searching for an existing request.
- **Make an issue a sub-issue of a parent**: Use GitHub's sub-issue link where available; otherwise link the qualified issue URLs in both bodies.
- **Blocking**: Record a blocked-by link where available, or a qualified GitHub issue URL. A ticket is unblocked when every blocker is closed as completed or not planned, matching the former Done, Canceled, or Duplicate states.
- **Comment on an issue**: Record decisions, progress, and evidence as issue comments.
- **Apply a triage role**: Set its stage and any readiness label per [triage-labels.md](triage-labels.md).
- **Close**: Comment the explanation, then close as completed for finished work or not planned for rejected work. Close duplicates as not planned and link the canonical issue.

## Pull requests

Code reaches `main` through GitHub PRs. Link every included issue in the PR body. Use `Closes #123` when the PR completes a local issue, or `Closes owner/repo#123` for a cross-repository issue. Verify acceptance after merge; close manually if the PR targets a non-default branch or automation does not apply.

## When a skill says "publish to the issue tracker"

Create an issue in `BuckanovNikita/cveta2` after searching for an existing one.

## When a skill says "fetch the relevant ticket"

Read its GitHub issue body and comments, including linked issues and PRs.

## Wayfinding operations

Used by `/wayfinder`. The **map** is one issue with **child** issues as tickets. Title and body carry what the skill calls `wayfinder:` labels.

- **Map**: an issue titled `Map: <effort>`, stage `In Progress`, holding the Notes / Decisions-so-far / Fog body.
- **Child ticket**: a sub-issue of the map, stage `Todo`. Its first body line is the type: `Type: research`, `prototype`, `grilling` or `task`.
- **Blocking**: see **Blocking** under Conventions.
- **Frontier query**: list the map's open sub-issues with `stage: Todo`; drop any with an assignee or an open blocker; lowest issue number wins.
- **Claim**: assign yourself and set `stage: In Progress` as the session's first write.
- **Resolve**: comment with the answer, close as completed, then append a context pointer (gist + link) to the map's Decisions-so-far.
