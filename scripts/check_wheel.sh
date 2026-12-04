#!/usr/bin/env bash
# Exercise the sdist-built wheel as a downstream CLI and Python library user.
# Usage: check_wheel.sh [DIST_DIR]
# With DIST_DIR, check the single wheel already there and build nothing.
set -euo pipefail
project=$(cd "$(dirname "$0")/.." && pwd)
dist=
if [ "$#" -gt 0 ]; then
    dist=$(cd "$1" && pwd)
    wheels=("$dist"/*.whl)
    if [ "${#wheels[@]}" -ne 1 ] || [ ! -f "${wheels[0]}" ]; then
        echo "check_wheel.sh: $dist must contain exactly one *.whl" >&2
        exit 1
    fi
fi
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
cd "$scratch"
unset PYTHONPATH MYPYPATH
export CVETA2_CONFIG="$scratch/personal.yaml"
export CVETA2_GLOBAL_CONFIG="$scratch/global.yaml"
export CVAT_HOST="https://unreachable.invalid" CVAT_ORGANIZATION="obsolete"
export CVETA2_PROJECT_CONFIG="$scratch/missing.yaml" CVETA2_CLEARML="obsolete"
export CVAT_USERNAME="wheel-user" CVAT_PASSWORD="wheel-password"
printf 'schema_version: 1\ncvat:\n  host: https://team.example\n  organization: team\nprojects: {}\n' > "$CVETA2_GLOBAL_CONFIG"


# By default uv build creates the sdist first, then builds the wheel from it.
if [ -z "$dist" ]; then
    dist="$scratch/dist"
    uv build "$project" --out-dir "$dist"
fi
for version in 3.12 3.13; do
    mkdir "$scratch/$version"
    cd "$scratch/$version"
    uv venv --python "$version" venv
    python="$PWD/venv/bin/python"
    uv pip install --python "$python" --no-deps "$dist"/*.whl
    # Treat the wheel's own runtime requirements as direct inputs to the resolver.
    "$python" -Ic 'from importlib.metadata import requires; print(*requires("cveta2"), sep="\n")' > requirements.txt
    uv pip install --python "$python" --resolution lowest-direct -r requirements.txt
    uv pip check --python "$python"
    venv/bin/cveta2 doctor >/dev/null
    venv/bin/cveta2 --help >/dev/null
    "$python" -Im cveta2 --help >/dev/null
    "$python" -Ic 'from importlib.metadata import version; print(version("cveta2"))' > expected-version
    venv/bin/cveta2 --version > console-version
    "$python" -Im cveta2 --version > module-version
    diff -u expected-version console-version
    diff -u expected-version module-version
    "$python" -I - <<'PY'
import re
from importlib.metadata import metadata, requires, version
from importlib.resources import files
from pathlib import Path

from PIL import Image

import cveta2

assert files("cveta2").joinpath("py.typed").is_file()
package = metadata("cveta2")
description = package["Description"]
assert package.get_all("License-File") == ["LICENSE"], package.get_all("License-File")
# PyPI serves the description from pypi.org, so a relative target is a dead link there,
# and it shows a mermaid fence as source text.
assert not re.search(r"\]\((?!https?://|mailto:|#)", description), "relative link in the PyPI description"
assert "```mermaid" not in description
# The link rewrite also turns a relative image into a GitHub page URL, which PyPI cannot show.
assert not re.search(r"!\[[^\]]*\]\([^)]*/blob/", description), "image in the PyPI description points at a GitHub page"
assert f"/blob/v{version('cveta2')}/GLOSSARY.md#" in description
assert not [line for line in requires("cveta2") or [] if " @ " in line], "direct reference in Requires-Dist"
config = cveta2.CvatConfig.load()
assert (config.host, config.organization) == ("https://team.example", "team")
assert (config.username, config.password) == ("wheel-user", "wheel-password")
image = Path("frame.png")
Image.new("RGB", (80, 40)).save(image)
csv = Path("dataset.csv")
csv.write_text(
    "image_name,image_width,image_height,instance_shape,instance_label,split,bbox_x_tl,bbox_y_tl,bbox_x_br,bbox_y_br\n"
    "frame.png,80,40,box,cat,train,10,5,40,35\n",
    encoding="utf-8",
)
output = cveta2.convert_to_yolo(csv, "yolo", image_dirs=[image.parent], link_mode="copy")
assert (output / "images/train/frame.png").read_bytes() == image.read_bytes()
label = (output / "labels/train/frame.txt").read_text(encoding="utf-8").split()
assert [float(value) for value in label] == [0, 0.3125, 0.5, 0.375, 0.75], label
PY

    # Pinned: this script runs at every release tag, and a change in mypy's output there
    # would keep that version off PyPI. Keep it in step with the mypy version in uv.lock.
    uv pip install --python "$python" 'mypy==2.3.0'
    printf 'from cveta2 import Connection\nConnection(host="https://cvat.example")\n' > valid.py
    venv/bin/mypy --config-file= --strict valid.py
    printf 'from cveta2 import Connection\nConnection(host=123)\n' > invalid.py
    if venv/bin/mypy --config-file= --strict invalid.py > diagnostics; then
        echo "mypy accepted an integer Connection host" >&2
        exit 1
    fi
    grep -E 'invalid\.py:2:.*"host".*\[arg-type\]' diagnostics
done
