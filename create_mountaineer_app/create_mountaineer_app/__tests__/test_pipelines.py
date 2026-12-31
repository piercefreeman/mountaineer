import os
import subprocess
import sys
from functools import partial
from itertools import product
from pathlib import Path
from unittest.mock import Mock

import pytest
import yaml
from click.testing import CliRunner

from create_mountaineer_app import cli
from create_mountaineer_app.builder import build_project
from create_mountaineer_app.enums import PackageManager
from create_mountaineer_app.generation import ProjectMetadata


@pytest.mark.parametrize("kamal,ci", product([True, False], repeat=2))
def test_pipeline_prompts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kamal: bool, ci: bool
):
    def confirm(prompt, *, default):
        if "Kamal" in prompt:
            assert default is True
            return Mock(unsafe_ask=lambda: kamal)
        if "GitHub Actions" in prompt:
            assert default is True
            return Mock(unsafe_ask=lambda: ci)
        return Mock(unsafe_ask=lambda: default)

    monkeypatch.setattr(cli.questionary, "confirm", confirm)
    monkeypatch.setattr(
        cli.questionary, "text", lambda _: Mock(unsafe_ask=lambda: "demo-app")
    )
    monkeypatch.setattr(
        cli.questionary, "rawselect", Mock(return_value=Mock(unsafe_ask=lambda: "no"))
    )
    monkeypatch.setattr(cli, "prompt_author", lambda: ("Test", "test@example.com"))
    monkeypatch.setattr(cli, "prompt_package_manager", lambda: PackageManager.UV)
    monkeypatch.setattr(
        cli, "build_project", partial(build_project, install_deps=False)
    )

    result = CliRunner().invoke(cli.main, ["--output-path", str(tmp_path)])
    assert result.exit_code == 0, result.output
    assert (tmp_path / "infrastructure").exists() == kamal
    assert (tmp_path / ".github").exists() == ci
    assert (tmp_path / "demo_app/__tests__/test_app.py").exists() == ci


@pytest.fixture
def project(tmp_path: Path) -> ProjectMetadata:
    return ProjectMetadata(
        project_name="demo_app",
        author_name="Test",
        author_email="test@example.com",
        project_path=tmp_path,
        package_manager=PackageManager.UV,
        use_tailwind=True,
        editor_config=None,
        create_stub_files=True,
        mountaineer_min_version="0.1.0",
    )


def test_deploy_command(project: ProjectMetadata, tmp_path: Path):
    project.project_path = tmp_path / "app"
    build_project(project, install_deps=False)
    root = project.project_path
    # Invoke the wrapper outside the project, with a stand-in for kamal-py.
    kamal = tmp_path / "kamal-py"
    kamal.write_text('#!/bin/sh\npwd\nprintf "%s\\n" "$@"\n')
    kamal.chmod(0o755)
    script = root / "infrastructure/deploy.sh"
    for args in ([], ["setup"], ["app", "exec", "migrate apply"]):
        cwd, flag, config_path, *command = subprocess.check_output(
            [script, *args],
            cwd=tmp_path,
            env={**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}"},
            text=True,
        ).splitlines()
        assert Path(cwd) == root
        assert flag == "-c"
        assert command == (args or ["deploy"])

    config = yaml.safe_load((root / config_path).read_text())
    db = config["accessories"]["db"]
    assert config["env"]["clear"]["POSTGRES_HOST"] == f"{config['service']}-db"
    assert db["env"]["secret"] == config["env"]["secret"] == ["POSTGRES_PASSWORD"]
    assert db["host"] in config["servers"]["web"]
    assert not (root / config["secrets_path"]).exists()
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(
        ["git", "check-ignore", config["secrets_path"]], cwd=root, check=True
    )


@pytest.mark.parametrize("manager,stubs", product(PackageManager, [True, False]))
def test_generated_ci(project: ProjectMetadata, manager: PackageManager, stubs: bool):
    project.package_manager = manager
    project.create_stub_files = stubs
    build_project(project, install_deps=False)
    root = project.project_path
    workflow = yaml.load(
        (root / ".github/workflows/ci.yml").read_text(), Loader=yaml.BaseLoader
    )
    assert "pull_request" in workflow["on"]
    assert workflow["permissions"] == {"contents": "read"}
    job = workflow["jobs"]["checks"]
    assert (
        job["services"]["postgres"]["env"]["POSTGRES_PASSWORD"]
        == job["env"]["POSTGRES_PASSWORD"]
    )
    for step in job["steps"]:
        if "working-directory" in step:
            assert (root / step["working-directory"] / "package.json").is_file()
    for args in (["check", "."], ["format", "--check", "."]):
        subprocess.run([sys.executable, "-m", "ruff", *args], cwd=root, check=True)
