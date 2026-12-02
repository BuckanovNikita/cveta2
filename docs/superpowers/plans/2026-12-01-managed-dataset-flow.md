# Managed dataset lifecycle

Design under discussion. The CLI and the Python `ManagedDataset` object enter the same operations. The two diagrams join at the finalized ClearML version. Dashed arrows show optional actions or proposed automation. [Detailed implementation plan](2026-12-01-managed-dataset.md)

## First manual walkthrough

The first acceptance exercise follows one operator through a dry run and a deliberate publication. Scheduler concurrency is deferred.

1. Run `dataset init` with the ordered sources. Open the generated `dataset.csv`, set the splits, and check the destination and optional `clearml.output_uri` in `dataset.yaml`.
2. Run `cveta2 dataset verify ./first --for-publish --output ./first-review`. Deliberately leave one split empty. The run must fail, name the affected image and preserve the draft. Assign its split in `./first/dataset.csv` and rerun verification.
3. Read the terminal summary of added and removed images, split changes, autofixes, quarantines, destination and next command. Inspect the cleaned rows and frozen class map in the ready preview. Read the report for fixes and `errors.csv` for findings. The operator decides whether to send that file to a CVAT review project.
4. Run `cveta2 dataset publish ./first` when satisfied. Publication rereads the editable draft. Use `cveta2 dataset get Quality/Steel/defects --output ./downloaded-version` and `cveta2 dataset verify ./downloaded-version` to check the finalized payload offline.
5. After a source changes, run `cveta2 dataset update Quality/Steel/defects --output ./next`. Verify and inspect `./next` the same way, then explicitly publish the child version. A successful manual run establishes that each step can be inspected before any scheduled cycle is introduced.

## 1. Initialize, verify and publish the first version

```mermaid
flowchart TD
    Init["init · ClearML name, registry URL, ordered sources"]
    Init --> CVAT["Inspect projects, labels, tasks and all jobs<br/>Fetch annotations and deletion evidence"]
    Init --> S3["Read each exact S3 CSV object<br/>Record the object version or ETag"]
    CVAT --> Partition["Partition by CVAT completion and deletion rules"]
    Partition --> Merge["Merge whole images by image_name<br/>Highest eligible task ID wins, then CSV source order"]
    S3 --> Merge
    Merge --> Draft["Editable dataset.csv and dataset.yaml<br/>tasks.yaml records source status and candidate index"]
    Partition --> Extended["extended/ · obsolete, in_progress and deleted<br/>Optional raw and per-task CSVs, one .csv.tar.gz each"]
    Draft --> Review["Inspect annotations and assign pending splits"]
    Review --> Verify["verify --for-publish · read registry and external images<br/>Apply eligible repairs and verify training rows"]
    Verify --> Diag["Local report.json and errors.csv<br/>All uploadable boxes for each image needing review"]
    Verify --> Ready{"Ready to publish?"}
    Ready -->|Blocked| Review
    Ready -->|Ready| Pub["publish · reread current files and registry<br/>Check supplied class map and expected parent"]
    Extended --> Pub
    Pub --> V1["Finalized ClearML version<br/>3 root files + declared extended archives"]
    V1 -.-> Get["get · writable copy pinned to this version"]
    Get --> Offline["verify · offline annotations, frozen classes,<br/>source history and archive structure"]
    Get -.-> Edit["Edit copy or update from local directory"]
    Edit -.-> Review
```

The published class dictionary uses registry number and name. `is_empty` is calculated after cleanup. The dataset carries its optional publication storage override in `dataset.yaml` under `clearml.output_uri`. Images remain external. The published `images.local_root` lists matching cveta2 cache directories.

## 2. Repeat an update cycle

```mermaid
flowchart TD
    Run["Acceptance runner starts one repeat cycle<br/>for PROJECT/subproject/dataset"]
    Run --> Pin["Resolve latest finalized version once; pin its ID"]
    Pin --> Compare["Read dataset.yaml and tasks.yaml<br/>Compare live CVAT job/task state and S3 object identities"]
    Compare --> Fetch["Reuse unchanged evidence; fetch new or changed sources<br/>If a winner vanished, read its fallback when needed"]
    Fetch --> Identity{"Same image name with conflicting dimensions?"}
    Identity -->|Yes| Conflict["Stop and report both sources for review"]
    Identity -->|No| Merge["Re-evaluate affected image names and extended tables<br/>Carry stable splits and unchanged reviewer removals"]
    Merge --> Draft["New editable draft and fetch snapshot"]
    Draft --> Verify["Verify with the current registry and external images<br/>Autofix eligible errors; compute classes on retained boxes"]
    Verify --> Diagnostics["Keep attempt report and review CSV locally"]
    Verify --> Gate{"Eligible for unattended publication?"}
    Gate -->|New accepted image has no split| Fail["Fail the run, keep the draft<br/>and list all unsplit images"]
    Gate -->|Any image quarantined| Hold["Hold draft and diagnostics for review"]
    Gate -->|Other publication blocker| Blocked["Report blocker and stop publication"]
    Fail -->|Reviewer assigns splits in the saved draft| Verify
    Hold -->|Local correction| Verify
    Diagnostics -.-> Upload["Reviewer explicitly uploads errors.csv to a chosen CVAT project<br/>Valid sibling boxes and issues at the affected regions"]
    Upload -.-> Accepted["Reviewer corrects annotations<br/>All jobs reach acceptance/completed"]
    Accepted -.->|Review task belongs to a configured source| Run
    Gate -->|Eligible| Delta{"Rows, frozen classes, or meaningful<br/>source history or extended tables changed?"}
    Delta -->|No| Noop["Finish without a new version"]
    Delta -->|Yes| Pub["Publish current files; repeat verification<br/>Recheck parent and read output URI from dataset.yaml"]
    Pub -->|Parent advanced| Stale["Discard stale publication attempt<br/>Re-evaluate against the new parent"]
    Stale -.-> Run
    Pub -->|Write outcome uncertain| Recover["Reconcile the created ClearML child ID<br/>before another create attempt"]
    Recover -.->|Finalization confirmed| Done["Record finalized version and run outcome"]
    Pub -->|Finalized| Done
    Noop -.-> Next["Next invocation"]
    Done -.-> Next
    Next -.-> Run
```

A CVAT job changing stage warrants a version even when the training rows are identical. A registry rename can also change the frozen class map. A timestamp that only records when this run looked at a source cannot by itself justify a version. A failed source read leaves the previous complete snapshot usable.

## Implementation and end-to-end proof

[Open the standalone ticket diagram](2026-12-01-managed-dataset-tickets.svg). Numbers identify the eight implementation tickets. Each arrow points from a blocking ticket to its consumer.

```mermaid
flowchart TD
    T1["1 · Open and verify a local version<br/>Offline CLI and typed Python metadata"]
    T2["2 · Get a writable ClearML checkout<br/>Pin version and preserve published bytes"]
    T3["3 · Initialize from CVAT and S3<br/>First merge, snapshot and compressed tables"]
    T4["4 · Update incrementally<br/>Fetch changes and preserve reviewer edits"]
    T5["5 · Preview publication<br/>Autofix, frozen classes, blockers and next command"]
    T6["6 · Export whole images for CVAT review<br/>Five shapes, two correctly placed issues"]
    T7["7 · Publish a verified child version<br/>Dataset-owned storage and stale-parent checks"]
    T8["8 · Automate first publication and repeat cycles<br/>Real CVAT, S3 and ClearML replay"]
    T1 --> T2
    T1 --> T3
    T1 --> T5
    T2 --> T4
    T3 --> T4
    T5 --> T6
    T2 --> T7
    T6 --> T7
    T4 --> T8
    T7 --> T8
    classDef base fill:#e7f1ff,stroke:#385b87,color:#13243d
    classDef product fill:#f3f5f8,stroke:#61718b,color:#142135
    classDef acceptance fill:#def5ec,stroke:#2e785d,color:#103a2d
    class T1 base
    class T2,T3,T4,T5,T6,T7 product
    class T8 acceptance
```

Ticket 1 unlocks three independent demonstrations. Ticket 5 can use a real on-disk fixture before init lands. Ticket 7 uses a pinned checkout and the complete diagnostics from ticket 6. Ticket 8 joins both delivery paths and drives the operator’s commands without prompts or manual steps. Every slice that introduces a wait owns its progress output. The proposed ninth slice is exercised inside ticket 8 as an automated repeat-cycle test. The test harness invokes the public operations for published, unchanged, failed and held outcomes. Production scheduling and overlapping-run policy are deferred.

The live proof starts from two CVAT projects and an S3 CSV. Publish a first version, reopen it offline, run an unchanged cycle, then remove a winner and verify the fallback read. Complete a newer annotation for a previously removed image and confirm it returns. Upload a five-box review image and read back five shapes and two correctly placed issues. Finally, interrupt publication after child creation and verify that resuming accounts for the existing child.
