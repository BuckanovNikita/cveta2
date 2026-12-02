# Managed dataset live replay, 2026-12-01

The development stand ran CVAT, MinIO and ClearML. Each scenario owned its projects, task IDs and CSV objects. The replay used the public CLI and Python façade. The examples below are observations from that stand.

| Scenario | Observed result |
| --- | --- |
| First fetch and preview | Two CVAT projects and one S3 CSV produced five images. Verification listed all five missing splits and left the draft CSV byte-for-byte intact. After split assignment, the preview opened and verified offline. |
| Interrupted publication | The fixture dropped the response after ClearML finalized the first version. Retrying recovered `d7bc48e78fd642c2b4654ecc16eaafe0` and verified its nine files. The first version used the draft's S3 output URI. |
| Parent and child | A nested-name checkout verified with socket connections disabled and a fresh home/cache. A subsequent update dropped optional archives, used the SDK default destination and published child `7a214e750dbc47feb2775ea910b4ca70` with six files. Downloading the parent again reproduced its original nine files. |
| Operator review | On the five-box frame the server returned all five rectangles and two open overlap issues. On a second frame in a separate job it returned the valid sibling rectangle and one frame-level issue. The test read back labels, coordinates, job IDs and first comments. |
| Incremental reads | A no-change update made zero CVAT annotation-body and S3 CSV-body reads. The replay counted actual SDK calls for a removed winner, an available fallback, a restored image and a replaced S3 object. A conflicting image size preserved the source draft. |
| Repeated updates | Four versions finalized across the initial publication, a job-only change, a registry-only change and the repaired missing-split draft. Two unchanged cycles and two quarantine holds created no versions. CVAT task inventory stayed unchanged through the ordinary cycles. The class rename used a run-owned HTTP copy of the stand registry. |

Selected live output from the first-publication and operator-review scenarios:

```text
Сверка созданной версии ClearML d7bc48e78fd642c2b4654ecc16eaafe0 · started (0.0s)
Сверка созданной версии ClearML d7bc48e78fd642c2b4654ecc16eaafe0 · finished (0.9s)
Опубликована версия ClearML 7a214e750dbc47feb2775ea910b4ca70 · 1.0.1.
Загружено 6 аннотаций (2 изображений) в задачу 22
```

The reproducible scenarios are in [first publication](../../tests/integration/test_managed_dataset.py), [selective reads](../../tests/integration/test_managed_update.py), [CVAT review](../../tests/integration/test_managed_review.py) and [repeat cycles](../../tests/integration/test_managed_cycles.py).
