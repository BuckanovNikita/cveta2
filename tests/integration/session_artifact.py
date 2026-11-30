"""Build and retain the exact checkout wheel and locked runner image inputs."""

import hashlib
import json
import re
import shutil
import subprocess
import tempfile
import tomllib
from dataclasses import dataclass
from pathlib import Path

from packaging.utils import parse_wheel_filename
from packaging.version import Version

CONTRACT = "detection-dataset-contract"
EXPORT = ["uv", "export", "--locked", "--no-dev", "--no-emit-project", "--no-header"]
LOCAL_WHEEL = re.compile(r"file:///tmp/deps/([^/\s]+\.whl) --hash=sha256:([a-f0-9]{64})")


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
    requirements = context / "requirements.txt"
    for line in requirements.read_text(encoding="utf-8").splitlines():
        if match := LOCAL_WHEEL.fullmatch(line):
            filename, digest = match.groups()
            if _digest(context / "deps" / filename) != digest:
                raise ArtifactError(f"archived dependency wheel {filename} has a hash mismatch")
    wheel_sha = _digest(wheel)
    inputs = [revision, wheel.name, wheel_sha, _digest(context / "Dockerfile"), _digest(requirements)]
    key = hashlib.sha256(json.dumps(inputs).encode()).hexdigest()
    return Artifact(revision, wheel_sha, key)


def _stage_requirements(context: Path, root: Path, env: dict[str, str]) -> None:
    runtime = _command(EXPORT, root, env)
    matches = re.findall(rf"^{CONTRACT} @ (git\+https://[^\s]+@[a-f0-9]{{40}})$", runtime, re.MULTILINE)
    if len(matches) != 1:
        raise ArtifactError(f"expected one locked public HTTPS Git requirement for {CONTRACT}")

    with (root / "uv.lock").open("rb") as stream:
        packages = tomllib.load(stream)["package"]
    versions = {Version(package["version"]) for package in packages if package["name"] == CONTRACT}
    deps = context / "deps"
    deps.mkdir()
    requirement = matches[0]
    try:
        _command(
            [
                "uv",
                "run",
                "--no-project",
                "--python",
                "3.12",
                "--with",
                "pip",
                "python",
                "-m",
                "pip",
                "wheel",
                "--no-deps",
                "--wheel-dir",
                str(deps),
                requirement,
            ],
            root,
            env,
        )
    except ArtifactError as error:
        raise ArtifactError(f"failed to build {requirement}: {error}") from error
    wheels = list(deps.glob("*.whl"))
    if len(wheels) != 1:
        raise ArtifactError(f"expected one wheel from {requirement}")
    wheel = wheels[0]
    name, version, _, tags = parse_wheel_filename(wheel.name)
    if name != CONTRACT or versions != {version} or any(tag.platform != "any" for tag in tags):
        raise ArtifactError(f"unexpected wheel {wheel.name} from {requirement}")
    requirements = _command([*EXPORT, "--no-emit-package", CONTRACT], root, env)
    (context / "requirements.txt").write_text(
        f"{requirements}\nfile:///tmp/deps/{wheel.name} --hash=sha256:{_digest(wheel)}\n",
        encoding="utf-8",
    )


def _verified(context: Path, key: str) -> Artifact:
    try:
        artifact = _identify(context)
    except (OSError, ValueError) as error:
        raise ArtifactError(f"cannot read archived runner artifact {key} in {context.parent}") from error
    if artifact.key != key:
        raise ArtifactError(f"archived runner artifact {key} has changed")
    return artifact


def _publish(context: Path, cache: Path, key: str) -> Path:
    cache.mkdir(parents=True, exist_ok=True)
    target = cache / key
    if not target.exists():
        # Stage on the destination filesystem so concurrent readers see a complete context.
        with tempfile.TemporaryDirectory(dir=cache) as staging:
            copy = Path(staging) / "image"
            shutil.copytree(context, copy)
            _verified(copy, key)
            try:
                copy.rename(target)
            except OSError:
                if not target.is_dir():
                    raise
    _verified(target, key)
    return target


def runner_artifact(root: Path, replay: str | None, *, env: dict[str, str]) -> Artifact:
    """Build the working tree or restore a retained wheel and its Docker context."""
    cache = root / ".cache/session-artifacts"
    state = env.get("CVETA2_STAND_STATE_DIR")
    durable = (root / Path(state).expanduser() / "session-artifacts").resolve() if state else None
    if replay is None:
        cache.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=cache) as staging:
            context = Path(staging) / "image"
            context.mkdir()
            revision = _command(["git", "rev-parse", "HEAD"], root, env)
            (context / "revision").write_text(revision, encoding="ascii")
            _command(["uv", "build", "--wheel", "--out-dir", str(context)], root, env)
            _stage_requirements(context, root, env)
            shutil.copyfile(root / "tests/integration/runner/Dockerfile", context / "Dockerfile")
            replay = _identify(context).key
            _publish(context, cache, replay)
    if not re.fullmatch(r"[a-f0-9]{64}", replay):
        raise ArtifactError("expected the 64-character artifact ID from the command receipt")
    context = cache / replay
    if durable is not None and not context.exists():
        context = durable / replay
    artifact = _verified(context, replay)
    if durable is not None and context.parent != durable:
        _publish(context, durable, replay)
    _command(["docker", "build", "--load", "--tag", artifact.image, "."], context, env)
    return artifact
