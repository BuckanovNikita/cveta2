"""Build and retain the exact checkout wheel and locked runner image inputs."""

import hashlib
import json
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path


class ArtifactError(Exception):
    """A build or replay input is unavailable."""


def _command(args: list[str], root: Path, env: dict[str, str]) -> str:
    try:
        result = subprocess.run(args, cwd=root, env=env, check=True, stdout=subprocess.PIPE, text=True)  # noqa: S603
    except (FileNotFoundError, subprocess.CalledProcessError) as error:
        raise ArtifactError(f"runner build failed during {args[0]} {args[1]}: {error}") from error
    return result.stdout.strip()


def _digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


@dataclass(frozen=True)
class Artifact:
    """The package, Git revision and build inputs associated with a command."""

    revision: str
    wheel_sha256: str
    key: str

    @property
    def image(self) -> str:
        return f"cveta2/session-runner:{self.key}"


def _identify(context: Path) -> Artifact:
    (wheel,) = context.glob("*.whl")
    revision = (context / "revision").read_text(encoding="ascii")
    wheel_sha = _digest(wheel)
    inputs = [revision, wheel.name, wheel_sha, _digest(context / "Dockerfile"), _digest(context / "requirements.txt")]
    key = hashlib.sha256(json.dumps(inputs).encode()).hexdigest()
    return Artifact(revision, wheel_sha, key)


def runner_artifact(root: Path, replay: str | None, *, env: dict[str, str]) -> Artifact:
    """Build the working tree or restore a retained wheel and its Docker context."""
    cache = root / ".cache/session-artifacts"
    cache.mkdir(parents=True, exist_ok=True)
    if replay is None:
        with tempfile.TemporaryDirectory(dir=cache) as staging:
            context = Path(staging) / "image"
            context.mkdir()
            revision = _command(["git", "rev-parse", "HEAD"], root, env)
            (context / "revision").write_text(revision, encoding="ascii")
            _command(["uv", "build", "--wheel", "--out-dir", str(context)], root, env)
            _command(
                [
                    "uv",
                    "export",
                    "--locked",
                    "--no-dev",
                    "--no-emit-project",
                    "--no-header",
                    "--output-file",
                    str(context / "requirements.txt"),
                ],
                root,
                env,
            )
            shutil.copyfile(root / "tests/integration/runner/Dockerfile", context / "Dockerfile")
            replay = _identify(context).key
            try:
                context.rename(cache / replay)
            except OSError:
                if not (cache / replay).is_dir():
                    raise
    if not re.fullmatch(r"[a-f0-9]{64}", replay):
        raise ArtifactError("expected the 64-character artifact ID from the command receipt")
    context = cache / replay
    try:
        artifact = _identify(context)
    except (OSError, ValueError) as error:
        raise ArtifactError(f"cannot read archived runner artifact {replay} in {cache}") from error
    if artifact.key != replay:
        raise ArtifactError(f"archived runner artifact {replay} has changed")
    _command(["docker", "build", "--load", "--tag", artifact.image, "."], context, env)
    return artifact
