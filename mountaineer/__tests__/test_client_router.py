import os
import subprocess
from pathlib import Path
from shutil import copy, copytree

import pytest

from mountaineer.__tests__.fixtures import get_fixture_path

ROOT = Path(__file__).resolve().parents[2]
VITE_ASSETS = ROOT / "crates" / "lib" / "vite" / "assets"
LOCATION_SOURCE = ROOT / "mountaineer" / "static" / "location.ts"


@pytest.mark.integration_tests
def test_client_router_keeps_layouts_mounted_across_navigation(tmp_path: Path):
    """
    Runs the client router that ships in every page bundle against a DOM, with
    real React, page bundles shaped like the ones Mountaineer generates, and
    the location hooks copied into every generated client. Also checks where
    page entries place error.tsx boundaries.

    """
    project = tmp_path / "project"
    copytree(get_fixture_path("client_router_project"), project)
    copy(VITE_ASSETS / "router.mjs", project / "router.mjs")
    copy(VITE_ASSETS / "entrypoints.mjs", project / "entrypoints.mjs")
    copy(LOCATION_SOURCE, project / "location.ts")

    env = dict(os.environ, CI="1")
    for command in (
        ["npm", "install", "--no-fund", "--no-audit"],
        ["node", "--test", "router.test.mjs", "entrypoints.test.mjs"],
    ):
        result = subprocess.run(
            command, cwd=project, env=env, capture_output=True, text=True
        )
        assert result.returncode == 0, (
            f"{' '.join(command)} failed\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
