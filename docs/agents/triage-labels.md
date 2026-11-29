# Triage roles

The skills speak of five triage roles and two category roles. In this repo a state role is a GitHub **stage label**; `ready-for-human` also carries its matching readiness label.

| Role in mattpocock/skills | In GitHub Issues                                  | Meaning                                  |
| ------------------------- | ------------------------------------------ | ---------------------------------------- |
| `needs-triage`            | label `stage: Triage` | Maintainer needs to evaluate this issue  |
| `needs-info`              | label `stage: Backlog`                           | Waiting on reporter for more information |
| `ready-for-agent`         | label `stage: Todo`                              | Fully specified, ready for an AFK agent  |
| `ready-for-human`         | label `stage: Triage` + label `ready-for-human`  | Requires human implementation            |
| `wontfix`                 | closed as not planned                          | Will not be actioned                     |

| Category role | GitHub label |
| ------------- | ------------ |
| `bug`         | `bug`        |
| `enhancement` | `enhancement`    |

When a skill says to apply a triage label, set the stage label from this table. Remove `ready-for-human` when that role changes.

"Unlabeled" and `needs-triage` are the same queue: publish an issue that has no role yet with `stage: Triage`.

`stage: In Progress` and `stage: In Review` are past triage; completed and duplicate issues are closed and carry no role. Triage queries skip a wayfinder map and its children.
