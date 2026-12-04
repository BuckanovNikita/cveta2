# Upload each release to PyPI from its tag and derive releases from merged changes

Pinned source references use `sv-vibe/cveta2@c16d58d999625983ab811c66620414f2d6d04516`.

## Package build

The package supplies the version and CLI entry point. The wheel ships the package, and the source distribution uses an explicit inclusion list. The licence text ships in both distributions. The PyPI description is `README.md` with relative links pointed at the release tag and the diagram replaced by a link. The build task removes its temporary output after validation. Users install from PyPI. Every runtime dependency resolves from PyPI because PyPI rejects direct references, which is why the detection dataset contract is its own PyPI project. Build and version configuration (`pyproject.toml`) · Build task (`Taskfile.yml`) · PyPI rejects direct references (`warehouse/forklift/metadata.py` in `pypi/warehouse`, error "Can't have direct dependency") · Packaging specification, [Version specifiers](https://packaging.python.org/en/latest/specifications/version-specifiers/): "Public index servers SHOULD NOT allow the use of direct references in uploaded distributions."

## Release trigger

A push to main, which is how a merged PR arrives, triggers a serialized job on main with full history. The deploy-key push of the release commit starts the job again; it ends before semantic-release when the subject of the tip of main starts with `chore(release): `. The trigger is not `pull_request_target`, which GitHub blocks on public repositories unless an Actions policy allows it. Semantic-release uses Conventional Commits to determine the package version, changelog and Git tag. The workflow runs with `--no-vcs-release`. The pushed tag starts the upload to PyPI. Release workflow (`.github/workflows/release.yml`) · Versioning rules (`pyproject.toml`)

## PyPI upload

`pypi.yml` runs on a `v*` tag push, or by hand from `main` with a tag. It is separate from the release job because it is keyed on the tag, sits outside the `release-main` concurrency group and never shares a job with the deploy key. The build job has no upload or write credentials. It refuses a tag that is not `chore(release): <version>` on `main`, builds once, and runs `twine check --strict` on both files and `scripts/check_wheel.sh` checks the wheel. The upload job runs no repository code and holds only `id-token: write` in the `pypi` environment, which accepts `v*` tags and `main`. PyPI Trusted Publishing means no token is stored. Renaming `pypi.yml`, the environment, the repository or the organization requires changing the publisher on PyPI first. Anyone who can push a `v*` tag can cause an upload, as anyone who can merge can cause a release. PyPI workflow (`.github/workflows/pypi.yml`) · Wheel check (`scripts/check_wheel.sh`)

## Recovery

PyPI never accepts different bytes under an uploaded file name, nor the name of a deleted file, so a bad upload is yanked and fixed by the next release. A failed upload is retried with "re-run failed jobs", which reuses the same files while the 7-day artifact exists. A tag-push run and its re-runs use `pypi.yml` from the tagged commit, so a defect in the workflow is fixed on `main` and the tag is uploaded with `gh workflow run pypi.yml --ref main -f tag=vX.Y.Z`. If no PyPI run appears for a new release tag, start it with `gh workflow run pypi.yml --ref main -f tag=vX.Y.Z`. The build always uses the tagged commit's package, README and `scripts/check_wheel.sh`: if a check fails there, that version stays off PyPI and the fix ships in the next release. If semantic-release pushed the release commit but not the tag, push the tag by hand. PyPI workflow (`.github/workflows/pypi.yml`)

## Main protection

A repository ruleset on `main` blocks deletion and force pushes and requires changes to arrive through a pull request, with no required approvals or status checks. The release job pushes the release commit and tag straight to `main`. `GITHUB_TOKEN` cannot be a ruleset bypass actor on a user-owned repository, so the job checks out with a write deploy key (secret `RELEASE_DEPLOY_KEY`) that the ruleset lists as a bypass actor. Do not add required signatures, required linear history or a required status check without changing the release job: the release commit is unsigned and is pushed without a pull request.

## Cost

Standard runners are free for a public repository, and the jobs use only `ubuntu-latest`. A private repository would be metered. Release workflow (`.github/workflows/release.yml`) · PyPI workflow (`.github/workflows/pypi.yml`)
