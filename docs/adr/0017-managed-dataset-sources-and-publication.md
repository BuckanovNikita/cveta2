# Keep a managed dataset’s update sources and class snapshot with each version

This decision describes the planned managed workflow. A version carries its annotations in `dataset.csv`, its class API URL and ordered CVAT project and S3 CSV sources in `dataset.yaml`, and its fetch snapshot in `tasks.yaml`. Two datasets using the same team configuration can therefore select different sources or give their CSV sources different precedence. ADRs 0003 and 0005 describe project defaults and team attachment for the existing standalone workflow.

An update identifies an image across sources by `image_name`. The highest eligible task ID wins for the whole image, including a task ID supplied by a CSV. A CSV row without a task ID ranks below every numbered task. Ties use the declared source order, including overlaps between two taskless CSVs. For example, reordering two such CSVs can change which boxes belong to a frame. Keeping this order in the version makes that choice recoverable. ADR 0009 describes whole-image conflict resolution in the standalone merge command.

Initialization performs the first full fetch of the declared sources. It writes the merged annotations to `dataset.csv` and the matching fetch snapshot to `tasks.yaml`, so the user can inspect the initial result and the first update has a baseline.

Schema v2 of `tasks.yaml` records source order, CVAT task and job state, S3 object identities and the declared archives. It includes tasks that supplied no published rows. Per-image candidates, frame records and annotation digests are absent. Old versions remain readable with schema v1 validation. Update and publication write schema v2.

Completed tasks are immutable. Corrections intended to supersede a reviewed annotation must arrive in another eligible task. With an unchanged inventory and available archive selection, update carries the reviewed CSV forward without downloading annotations. When ownership can change, update reconstructs candidates from source rows, reusing unchanged CVAT tasks from the previous raw archive when available. It can read a pinned previous S3 version to distinguish changed taskless rows from unrelated edits in the same CSV.

A reviewer can remove an image or correct its boxes. The same winning task retains that review decision. A new higher-ID winner replaces the whole image. For example, a newly completed task 15 cannot restore an image removed from task 20 while task 20 remains eligible. A task 30 containing that image can. When an unversioned CSV is overwritten, previous taskless rows may be unrecoverable and update takes the current winning source rows. An absent reviewed row and a vanished source can also leave the previous owner unknown. The inventory alone cannot recover that image history.

Offline verification checks the payload, ordered inventory and archives. For CVAT-only datasets it can check a row's eligible task ID. Proving which source won for an individual image requires source rows.

Publication runs full cveta2 verification with autofix and prepares `errors.csv` for review through `cveta2 upload`. It freezes the registry number and name for every API class in `dataset.yaml`. Each entry’s `is_empty` records whether the verified publication rows contain zero objects of that class. Publication fills an omitted dictionary and rejects a supplied dictionary that disagrees with the registry or those rows. This preserves the meaning of the published annotations across registry renames. ADR 0010 describes the existing standalone bundle and its class exclusion policy.

The verification report records successful repairs, including a bbox clipped to the image bounds. An unresolved finding selects the entire image for `errors.csv`. The review file is local and is available after both successful and declined publication attempts.

Images remain in external storage. A downloaded version must support verification of its annotations, frozen classes and update history on a clean machine with an empty cache and networking disabled. Inspecting image contents requires access to the external images.

## Uploading findings to CVAT

For each selected `image_name`, read all its boxes from the annotations submitted for verification, including when verification quarantined the whole image. Write every uploadable box once with its label and coordinates, using the corrected values for a successful autofix. Valid boxes and successfully repaired boxes have blank `issue_state` and `issue_text` unless they have another unresolved finding. This gives the reviewer the surrounding annotations on the same frame.

For each unresolved finding, set `issue_state` to the literal `new` and write the verification reason and what to inspect in `issue_text`. Locate the issue in original-image pixels using `bbox_x_tl`, `bbox_y_tl`, `bbox_x_br` and `bbox_y_br`. All four coordinates must be finite and describe a positive-area rectangle within the image. A finding on an uploadable box can use that box’s row. Additional issue locations or comments can use rows with a blank `instance_label` to avoid duplicating a shape. The upload command resolves the frame by image name in the new review task and opens the issue in the job covering that frame.

For a finding with no usable local rectangle, use the whole frame when its dimensions are known and say in the comment that the position covers the frame. If the image or its extent cannot be identified, record the reason in the verification report. The uploader skips an issue with incomplete coordinates.

The acceptance case uploads the generated file through `cveta2 upload` into a review task spanning two jobs, then reads back both shapes and issues. Give one image five uploadable boxes: two with unresolved findings, two valid and one successfully repaired. Assert that CVAT contains all five shapes exactly once with their expected labels and coordinates, and exactly two open issues at the affected boxes. Check the image, job, rectangle and first comment for each issue. Include a separate quarantined image with a malformed box and a valid sibling box to verify that the sibling reaches CVAT alongside the review issue.
