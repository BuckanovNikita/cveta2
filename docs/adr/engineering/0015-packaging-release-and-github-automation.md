# Build installable artifacts locally and derive releases from merged changes

Pinned source references use `BuckanovNikita/cveta2@8bf1e29ad4176e47419c87797b554315798051b3`.

## Package build

The package supplies the version and CLI entry point. The wheel ships the package, and the source distribution uses an explicit inclusion list. The build task removes its temporary output after validation. Users can install from a Git tag or revision. Build and version configuration (`pyproject.toml`) · Build task (`Taskfile.yml`)

## Release trigger

Semantic-release is the repository’s only GitHub Actions job. A push to main, which is how a merged PR arrives, triggers a serialized job on main with full history. The deploy-key push of the release commit starts the job again; it ends before semantic-release when the subject of the tip of main starts with `chore(release): `. The trigger is not `pull_request_target`, which GitHub blocks on public repositories unless an Actions policy allows it. Semantic-release uses Conventional Commits to determine the package version, changelog and Git tag. The workflow runs with `--no-vcs-release` and ends without publishing a wheel to a registry. Release workflow (`.github/workflows/release.yml`) · Versioning rules (`pyproject.toml`)

## Main protection

A repository ruleset on `main` blocks deletion and force pushes and requires changes to arrive through a pull request, with no required approvals or status checks. The release job pushes the release commit and tag straight to `main`. `GITHUB_TOKEN` cannot be a ruleset bypass actor on a user-owned repository, so the job checks out with a write deploy key (secret `RELEASE_DEPLOY_KEY`) that the ruleset lists as a bypass actor. Do not add required signatures, required linear history or a required status check without changing the release job: the release commit is unsigned and is pushed without a pull request.
