# Live stack recovery verification on 2026-11-30

## Supervised acceptance

The accepted revision was `2ad8433873e172057f5dd46f37cffb976ed94757`. The user-systemd run `01a22d63fe16ee0c538a81b04f05bcf9` completed with task and pytest exit status 0. An independent checkout observed the run after the submitting process exited. The receipt recorded namespace `cveta2-it-01a22d63fe16ee0c538a81b04f05bcf9` and UID `946bc0e1-baf9-4c63-81e0-905b2b3425fb`. Kubernetes confirmed deletion, the reservation was released and the supervisor removed its checkout after retaining coverage and results.

| Gate | Recorded result |
| --- | --- |
| Offline properties | 4436 passed, 188 warnings in 80.12s (0:01:20) |
| Full suite with live stack | 4490 passed, 758 warnings in 569.28s (0:09:29) |
| Live pytest cases passing setup, call and teardown | 54 of 54 |
| Total reported coverage | 96% |

The required cases passed for the installed CLI's normal fetch, visible and silent task ignores, an invalid source, the mixed-source workflow, CVAT configuration and shared cache. The full receipt is at `acceptance/01a22d63fe16ee0c538a81b04f05bcf9/result.json` in the verification state directory. The corresponding `run.log` and `.coverage` are retained alongside it.

## Concurrent agents and ownership

| Agent | Revision | Run ID | Namespace UID |
| --- | --- | --- | --- |
| A | `911f4be90e18dc41391e24524462eb8f517872c9` | `cb78fff358d148464137d172` | `839b801e-fe25-419e-97a0-b0231a20c1e2` |
| B | `314d3efbdebe2ff76d5860d8cafbf179e14bb8aa` | `cba6d038554f4800ef93c670` | `3f7d45d9-0f0c-4efc-bcee-a2b0686b209b` |
| C, admitted after requeue | `911f4be90e18dc41391e24524462eb8f517872c9` | `9316f3216547e7363d48cbe9` | `b9de5454-724b-48e4-b094-690195b0a6f3` |

A and B ran installed builds with separate PVCs, ports, MinIO buckets and CVAT projects. Each fetched eight seed images and 172 in-progress annotation rows. A refreshed its runner and retained byte-identical data. B fetched again with its original artifact and reproduced the images and table. Foreign stop failed. After explicit handoff the former owner could neither run nor stop the stand, and the new owner read the data and released A's slot.

C observed two holders, queue position 1 and a null namespace. Its short observer timeout returned 3 and the request remained queued. C cancelled `8832d4d8b9045fafb59f9896`, immediately rejoined as `9316f3216547e7363d48cbe9`, acquired the slot released by A and ran the installed CLI. B remained usable throughout. The teardown checks covered the stand namespaces, PVCs, PVs and owned forwards.

Two concurrent starts from the same checkout also joined one run at `6720060`. On the accepted revision both stand `01a22d6670cd3813d09c9926478fa75b` (UID `50d68f8d-8025-4447-9ea8-9309c8712690`) and the full acceptance stand were ready at `2026-11-30T17:06:49Z`. An independent process fetched the seeded data with the installed build while acceptance continued on its own stand.

## Replay, rollback and interruption

The packaging drill at `f453a94` built `detection-dataset-contract` from the public HTTPS URL at its full locked commit. A network-disabled runner passed `pip check`, imported version 1.0.0 and reported cveta2 0.24.0. A second checkout replayed the cached context with GitHub unreachable, and a modified dependency wheel was rejected before Docker ran. The wheel checks passed on Python 3.12 and 3.13.

A disposable source checkout built runner artifact `66a5043397bc6d112f3d4d3ecec9e252c1f1f9aafaeaff7a092b5bf16ed9e140` for revision `672006005d8b61a0f3cff2a71a7d551453406c16` and was deleted. A different checkout replayed the stored context in a fresh Kubernetes stand. The live receipt matched wheel SHA-256 `bb52bf35c74c2610361b903360e299471fa5885192bde3eb46409ee8ec8c3458`. A deliberately unavailable image triggered a real failed rollout. The recovery path restored the original pod template between generations 1 and 3, and the installed CLI returned the same dataset listing. An earlier attempt verified replay but its evidence parser rejected ordinary rollout output. The repeated drill captured the rollback and confirmed cleanup.

A separate supervisor was killed during its properties stage. Run `5a6573f90e254cada38f98163acc0dc1` remained observable as interrupted with its logs retained and checkout removed. On the accepted revision an isolated setup failure preserved the child exit code 47. With deletion temporarily suppressed only for its own namespace, the supervisor published an incomplete outcome and retained the exact checkout and namespace UID. The operator restored real deletion and confirmed cleanup. The two-stage owner crash and deliberate retention drill is recorded in [the owner-crash evidence](2026-11-30-owner-crash-drill.md). The CVAT Redis restart and health-gated reattach are recorded in [the attach evidence](2026-11-30-session-attach.md).

## Capacity and cleanup

The approved retirements removed `cveta2-it-20261128-211952-4e5a` and `cveta2-it-20261129-092730-d9ee` and their bound 5 GiB CVAT volumes. Free pod slots rose from 11 to 37 on the 110-slot node. At the end of these drills the coordinator reported zero active reservations and zero queued runs, with 37 free pod slots. The two unknown legacy stands ending in 4c81 and c815 were still present with their recorded UIDs.

The repository janitor ran from the accepted revision on its regular half-hour timer at 20:00:04 MSK, with exit 0. It skipped both legacy stands. The shared collector retained its existing dry-run schedule and excludes repository-owned stands. The deployed configuration and reversal procedure are in [the cutover evidence](2026-11-30-janitor-cutover.md).
