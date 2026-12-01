"""What Git would and would not commit. Secrets and map data must never reach a public repository."""

import os
import shutil
import subprocess

import pytest

from conftest import ROOT

NEVER_COMMITTED = [
    ".tsroutes/handle-secret-ad",  # signing secret of a region
    ".tsroutes/options-platform",  # remembered deploy options, may hold an e-mail address
    "my-state/handle-secret-ie",  # the same secret when TSROUTES_STATE_DIR is inside the project
    ".env",
    ".env.local",
    "data/ie/tiles.tar",
    "data/ie/ie.osm.pbf",
    "nz.osm.pbf",
    ".venv/bin/python",
    "src/tsroutes/__pycache__/api.cpython-313.pyc",
    "src/tsroutes.egg-info/PKG-INFO",
    "build/lib/tsroutes/api.py",
    ".pytest_cache/README.md",
    ".coverage",
    ".build/outputs-platform.json",
    ".build/image-ad/data/tiles.tar",
    "cdk.out/manifest.json",
    "cdk.context.json",
    "node_modules/aws-cdk/bin/cdk",
    "update.log",
    ".DS_Store",
    "docs/.DS_Store",
    ".vscode/settings.json",
    ".tsroutes/aws-account",
    "verify.local.sh",
]
ALWAYS_COMMITTED = [
    ".gitignore",
    ".env.example",
    "config/project.json",
    "config/regions/nz.json",  # a region made with scripts/new_region.sh
    "api/openapi.json",
    "cdk.json",
    "pyproject.toml",
    "requirements.txt",
    "run.sh",
    "scripts/build.sh",
    "scripts/build_region.py",
    "infra/Dockerfile",
    "src/tsroutes/platform/console.html",
    "src/tsroutes/data/tables.py",  # only the top-level data/ folder is map data
    "tests/data/sample.json",
    "docs/scripts.md",
    "scripts/verify.sh",
]


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
def test_gitignore_keeps_secrets_and_map_data_out(tmp_path):
    # The developer's own global ignore file must not hide a gap in the project's .gitignore.
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True, env=env)
    shutil.copy2(ROOT / ".gitignore", tmp_path / ".gitignore")
    for name in NEVER_COMMITTED + ALWAYS_COMMITTED:
        if name != ".gitignore":
            (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
            (tmp_path / name).write_text("x")
    result = subprocess.run(["git", "check-ignore", *NEVER_COMMITTED, *ALWAYS_COMMITTED], cwd=tmp_path, env=env, capture_output=True, text=True)
    ignored = set(result.stdout.split())
    assert set(NEVER_COMMITTED) - ignored == set(), "these would be committed"
    assert ignored & set(ALWAYS_COMMITTED) == set(), "these would be left out of the repository"


def test_gitignore_has_no_comments_after_patterns():
    # Git only treats a whole line starting with # as a comment; "data/  # maps" would match nothing.
    for line in (ROOT / ".gitignore").read_text().splitlines():
        assert line.startswith("#") or "#" not in line, line
