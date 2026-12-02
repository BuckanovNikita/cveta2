# Preserve the user’s published split for each image

Pinned source references use `BuckanovNikita/cveta2@8bf1e29ad4176e47419c87797b554315798051b3`.

The user assigns each new image to train, val or test. An empty split is pending during preparation and prevents publication.

Bundle preparation matches each image by name and fills empty split cells when the image’s other split cells agree with the parent.

Changing a published assignment requires `--force-resplit` on the publishing command.

A published split makes evaluation comparable across versions. Moving copies of the same image between train and test risks evaluation leakage. The flag makes a deliberate resplit visible. splits tests (`tests/bundle/test_splits.py`)
