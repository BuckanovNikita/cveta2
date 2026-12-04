"""Exercise the installed CLI and Python API inside a seeded live runner."""

import atexit
import os
import pty
import select
import shutil
import subprocess
import sys
import time
from contextlib import suppress
from pathlib import Path

import yaml
from cvat_sdk.core.client import Client
from loguru import logger

root = Path("/workspace") / ("replay-" + os.urandom(4).hex())
root.mkdir(mode=0o700)
atexit.register(shutil.rmtree, root, ignore_errors=True)
source = yaml.safe_load(Path(os.environ["CVETA2_GLOBAL_CONFIG"]).read_text())
folders = [root / "cache-a", root / "cache-b"]
for folder in folders:
    folder.mkdir(exist_ok=True)
source["cache_folders"] = list(map(str, folders))
source["projects"]["seeded"]["publication"]["clearml"]["dataset"] = "retail-shelves"
team = root / "team.yaml"
team.write_text(yaml.safe_dump(source))
original_team = team.read_bytes()
env = dict(os.environ, CVETA2_CONFIG=str(root / "personal.yaml"), CVETA2_GLOBAL_CONFIG=str(team), TERM="xterm")
user, password = env["CVAT_USERNAME"], env["CVAT_PASSWORD"]
personal = Path(env["CVETA2_CONFIG"])


def setup(responses: list[tuple[str, str]]) -> int:
    master, slave = pty.openpty()
    proc = subprocess.Popen(
        ["/usr/local/bin/cveta2", "setup"], cwd=root, env=env, stdin=slave, stdout=slave, stderr=slave
    )
    os.close(slave)
    pending = list(responses)
    buf = b""
    end = time.monotonic() + 120
    try:
        while proc.poll() is None and time.monotonic() < end:
            ready, _, _ = select.select([master], [], [], 0.2)
            if ready:
                try:
                    buf += os.read(master, 65536)
                except OSError:
                    break
            if pending and pending[0][0].encode() in buf:
                _, value = pending.pop(0)
                time.sleep(0.5)
                os.write(master, value.encode() + (b"" if value == "y" else b"\n"))
                buf = b""
        if proc.poll() is None:
            with suppress(subprocess.TimeoutExpired):
                proc.wait(timeout=5)
        if proc.poll() is None:
            raise RuntimeError("setup prompt timed out")
        if pending:
            raise RuntimeError("setup ended before all prompts")
        return proc.returncode
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        os.close(master)


def fresh(password_value: str) -> int:
    return setup([("Файл общей конфигурации", ""), ("Имя пользователя CVAT", user), ("Пароль CVAT", password_value)])


assert fresh("wrong-password") != 0
assert not personal.exists()
logger.info("bad credentials rejected without personal file")
assert fresh(password) == 0
saved = yaml.safe_load(personal.read_text())
assert set(saved) == {"schema_version", "global_config", "cvat"}
assert saved["schema_version"] == 2
logger.info("first setup verified")
legacy = yaml.safe_dump(
    {
        "cvat": {
            "host": source["cvat"]["host"],
            "organization": source["cvat"]["organization"],
            "username": user,
            "password": password,
        },
        "image_cache": {"old": str(root / "legacy-cache")},
        "sync_roots": {"old": "s3://old"},
        "ignore": {"old": [101]},
        "cache": {"images_root": str(root / "legacy-cache")},
        "upload": {"image_quality": 0},
        "clearml": {
            "enabled": True,
            "projects": {"seeded": {"clearml_project": "obsolete", "clearml_dataset": "obsolete"}},
        },
    }
).encode()
personal.write_bytes(legacy)
legacy_cache = root / "legacy-cache"
legacy_cache.mkdir(exist_ok=True)
(legacy_cache / "keep").write_text("retained")
assert (
    setup([("Файл общей конфигурации", ""), ("Использовать сохранённые", "y"), ("Проверить доступ и сохранить", "y")])
    == 0
)
backup = personal.with_name(personal.name + ".pre-migration.bak")
assert backup.read_bytes() == legacy
assert backup.stat().st_mode & 0o777 == 0o600
assert personal.stat().st_mode & 0o777 == 0o600
saved = yaml.safe_load(personal.read_text())
assert set(saved) == {"schema_version", "global_config", "cvat"}
assert saved["schema_version"] == 2
assert saved["global_config"] == str(team)
assert saved["cvat"] == {"username": user, "password": password}
assert (legacy_cache / "keep").read_text() == "retained"
assert team.read_bytes() == original_team
logger.info("legacy upgrade preserved backup, old cache and team file")
name = env["INTEGRATION_RUN_TAG"] + " coco8-dev"
env["REPLAY_PROJECT"] = name
env["REPLAY_OUTPUT"] = str(root / "api")
# Both fetches opt out of annotation promotion: the seeded project is shared and its jobs must not change.
subprocess.run(  # noqa: S603 - fixed runner executable and seeded project
    ["/usr/local/bin/cveta2", "fetch", "-p", name, "--no-skip-validation", "-o", str(root / "cli")],
    env=env,
    cwd=root,
    check=True,
)
subprocess.run(
    [
        sys.executable,
        "-c",
        (
            "import cveta2,os; "
            'cveta2.fetch(os.environ["REPLAY_PROJECT"], os.environ["REPLAY_OUTPUT"], skip_validation=False)'
        ),
    ],
    env=env,
    cwd=root,
    check=True,
)
for output in ("cli", "api"):
    draft = yaml.safe_load((root / output / "dataset.yaml").read_text())
    assert draft["clearml"]["project"] == env["INTEGRATION_RUN_TAG"]
    assert draft["clearml"]["dataset"] == "retail-shelves"
assert all(any(path.is_file() for path in (folder / "images").rglob("*")) for folder in folders)
logger.info("installed CLI and API fetch passed with team publication and two caches")

personal = root / "offline-personal.yaml"
env["CVETA2_CONFIG"] = str(personal)
a, b = folders
a_off, b_off = root / "cache-a.off", root / "cache-b.off"
try:
    a.rename(a_off)
    assert fresh(password) == 0
    personal.unlink()
    b.rename(b_off)
    assert fresh(password) != 0
    assert not personal.exists()
finally:
    if a_off.exists():
        a_off.rename(a)
    if b_off.exists():
        b_off.rename(b)
assert fresh(password) == 0
assert personal.exists()
logger.info("One offline folder works; two fail; restored folders permit retry")

with Client(env["INTEGRATION_CVAT_HOST"], check_server_version=False) as client:
    client.login((user, password))
    organization = client.organizations.create({"slug": "empty-" + os.urandom(4).hex()})
    try:
        source["cvat"]["organization"] = organization.slug
        source["projects"] = {}
        team.write_text(yaml.safe_dump(source))
        personal = root / "empty-personal.yaml"
        env["CVETA2_CONFIG"] = str(personal)
        assert fresh(password) == 0
        assert personal.exists()
        logger.info("Authenticated empty workspace accepted")
    finally:
        organization.remove()
