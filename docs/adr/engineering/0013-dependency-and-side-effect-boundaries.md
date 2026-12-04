# Enforce inward dependencies and isolate external effects

Pinned source references use `BuckanovNikita/cveta2@8bf1e29ad4176e47419c87797b554315798051b3`.

## Import direction

Public compatibility modules depend inward through interfaces, composition, adapters, application and domain. Use cases and client orchestration consume neutral contracts. Composition supplies implementations. Protected imports confine each SDK to its adapter, so a CVAT SDK import from domain code violates the contract. `adapters.files` and `adapters.s3` may import each other, because work on the shared cache folders spans both: the layers contract of the outgoing adapters and the sibling-cycle contract exempt `adapters.files` importing `adapters.s3`. The S3 SDK stays confined to `adapters.s3`, and no two modules of the two packages may import each other in a cycle. Import-linter contracts (`pyproject.toml`) · Architecture checks (`tests/test_architecture.py`)

## Effect ownership

Check where HTTP requests, disk writes and prompts occur, including calls hidden behind aliases. Fake CVAT and S3 services let offline tests observe rows, files and remote writes at the product boundary. Effect checks (`tests/architecture_effects.py`) · Fake CVAT (`tests/fixtures/fake_cvat_api.py`) · Fake S3 (`tests/fixtures/fake_s3.py`)
