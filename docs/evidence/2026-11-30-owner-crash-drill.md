# Owner crash and retention publication drill on 2026-11-30

Candidate `672006005d8b61a0f3cff2a71a7d551453406c16` passed
`uv run --locked task check`. The preceding trial at `ca2d834` exposed a
stale provisioning transition after namespace deletion. Both trials removed
their disposable resources.

The rerun used the Kubernetes coordinator `cveta2-crash-drill-c0eaed0c`
(UID `179c8b16-0138-44fc-ad67-046f9bab490b`) and a 30-second test TTL.
It used the real registry, Lease, namespace creation, retention and janitor
paths. The harness bypassed the node capacity probe. It created namespaces,
quotas and Secrets without deploying workloads or requesting storage.

| Kill point or control | Result |
| --- | --- |
| `crash-c0eaed0c-reserved` after reservation | No namespace was created. Reconciliation marked the claim expired and rejected the stale transition. |
| `crash-c0eaed0c-partial` after namespace creation, before retention publication | Namespace UID `a1338469-42cd-4bee-8031-383f9e2150b3` was automatic even though keep was requested. The report-only sweep selected it without deleting it. The apply sweep removed it. A different owner and a stale provisioning transition were both rejected. |
| `crash-c0eaed0c-published` after the retention patch, before registry reconciliation | Namespace UID `adeacd5d-5159-454d-8d47-d32b27592394` survived expiry. Status returned ready from its retained namespace intent while the stored registry state still said provisioning. |
| `crash-c0eaed0c-failed` deliberately kept after failure | Namespace UID `00d1cf27-d898-4bad-92ed-312648a34a92` remained kept and reported failed_retained. It survived expiry with the same UID. |

All three kill points used SIGKILL. Two replacement requests acquired the two
reclaimed coordinator claims. The drill then deleted its retained controls
and coordinator using UID and resource version preconditions and verified
that they were gone. No other stand was mutated.

The regular janitor timer was active and enabled, with its next scheduled
tick at 20:00 MSK. The journal showed the earlier 19:43:03 MSK invocation
completing. The regular 20:00 tick was pending when the drill finished.
