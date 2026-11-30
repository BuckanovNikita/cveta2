# Lifecycle coordination drills, 2026-11-30

The implementation worktree used Docker Desktop and separate temporary
coordinator namespaces. No changes were made to the shared janitor or any
pre-existing namespace.

- With `data.limit=0`, ran `lifecycle admit RUN --timeout 30` in a background
  process and inspected it with `lifecycle status --json RUN`. The request
  reported queue position 1. `lifecycle wait RUN --timeout 1` exited 3 while
  the request remained first in line. `lifecycle cancel RUN` withdrew the
  request, the admission process exited 3, and status reported cancellation
  with a null namespace.
- With `data.limit=2`, ran `lifecycle check` successfully against the
  disposable coordinator. Inventory at that point showed 110 allocatable pod
  slots and 73 non-terminal assigned pods. The default StorageClass used
  `docker.io/hostpath` with immediate binding. No live PVC binding was tested.
- Ran `lifecycle janitor` in report-only mode against the stand. It left the
  legacy sessions untouched. In an isolated coordinator, called the same
  cleanup policy with a disposable expired automatic namespace, an active
  namespace, a kept workspace, an unrelated namespace, and a renewal canary.
  The apply pass collected the expired namespace. The active, kept and
  unrelated namespaces survived. Deletion using the canary's pre-renewal
  resource version failed, and the apply pass preserved the renewed canary.
  Teardown removed all disposable namespaces and coordinators.

A later grant drill launched two independent admission processes against a
fresh coordinator. One process secured a reservation. The other reported
5 available pod slots against the 17-slot quota and expired with exit 3.
Available slots declined again while the request was queued. The drill did
not launch a namespace or demonstrate a second grant.

The full two-ready-stand, overflow and intervening-workload drills require the
integrated packaging, health and supervised acceptance changes. Scheduled
collection was not enabled.
