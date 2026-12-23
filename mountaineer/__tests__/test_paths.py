from json import dumps as json_dumps
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pytest

from mountaineer.controller import ControllerBase
from mountaineer.paths import (
    ManagedViewPath,
    generate_relative_import,
    is_path_file,
    resolve_package_path,
)


@pytest.mark.parametrize(
    "path,expected_is_file",
    [
        (
            Path("fake-dir/fileA.js"),
            True,
        ),
        (
            Path("fake-dir/folder"),
            False,
        ),
        (
            Path("fake-dir/.hidden-folder"),
            False,
        ),
        (
            Path("fake-dir/.hidden-file.js"),
            True,
        ),
    ],
)
def test_is_path_file_heuristic(path: Path, expected_is_file: Path):
    """
    By providing paths that don't actually exist, we force our function
    to use the heuristic
    """
    assert not path.exists()
    assert is_path_file(path) == expected_is_file


@pytest.mark.parametrize(
    "current_import,desired_import,strip_js_extensions,expected",
    [
        (Path("src/fileA.js"), Path("src/fileB.js"), True, "./fileB"),
        (
            Path("src/fileA.js"),
            Path("src/subdir/fileB.js"),
            True,
            "./subdir/fileB",
        ),
        (Path("src/subdir/fileA.js"), Path("src/fileB.js"), True, "../fileB"),
        (
            Path("src/subdir/fileA.js"),
            Path("src/folderB/fileB.js"),
            True,
            "../folderB/fileB",
        ),
        (
            Path(
                "/Users/root/projects/mountaineer/ci_webapp/ci_webapp/views/app/home/.mountaineer"
            ),
            Path(
                "/Users/root/projects/mountaineer/ci_webapp/ci_webapp/views/.mountaineer/server.tsx"
            ),
            True,
            "../../../.mountaineer/server",
        ),
        (
            Path("src/subdir/fileA.js"),
            Path("src/folderB/fileB.js"),
            False,
            "../folderB/fileB.js",
        ),
    ],
)
def test_generate_relative_import(
    current_import: Path,
    desired_import: Path,
    strip_js_extensions: bool,
    expected: str,
):
    assert (
        generate_relative_import(
            current_import, desired_import, strip_js_extensions=strip_js_extensions
        )
        == expected
    )


def test_managed_view_path_not_inheriting_root_state():
    """
    Only ManagedViewPaths that are explicitly created with `from_view_root` should
    be considered root views. All other paths should be considered subviews.

    """
    root_path = ManagedViewPath.from_view_root("root_view")
    detail_path = root_path / "detail" / "page.tsx"
    not_root_path = ManagedViewPath("not_root_view")

    # Test root view construction - unless created with the class constructor
    # we don't know that the path is in fact a root view
    assert root_path.is_root_link is True
    assert detail_path.is_root_link is False
    assert not_root_path.is_root_link is False


def test_managed_view_path_inherits_root_pointer():
    """
    Ensure all path functions that create new paths will be of type
    ManagedViewPath instead of reverting to a Path.

    """
    root_path = ManagedViewPath.from_view_root("root_view")
    subpath = root_path / "subdir" / "file.tsx"

    def common_assert_path_type(path):
        assert isinstance(path, ManagedViewPath)
        assert path.is_root_link is False
        assert path.root_link == root_path

    # Test all path functions maintain the custom path class
    common_assert_path_type(subpath)
    common_assert_path_type(subpath.resolve())
    common_assert_path_type(subpath.absolute())
    common_assert_path_type(subpath.relative_to(root_path))
    common_assert_path_type(subpath.with_name("new_name.tsx"))
    common_assert_path_type(subpath.with_suffix(".js"))
    common_assert_path_type(subpath.parent)


def test_managed_view_paths_code_directories(tmpdir):
    """
    Ensure that the paths can correctly derive the managed folders.

    """
    root_path = ManagedViewPath.from_view_root(tmpdir)
    assert root_path.get_managed_code_dir() == root_path / ".mountaineer"
    assert root_path.get_managed_static_dir() == root_path / ".mountaineer/static"
    assert root_path.get_managed_ssr_dir() == root_path / ".mountaineer/ssr"

    # Non-root paths should only yield the server directory
    non_root_path = root_path / "subdir"
    non_root_path.mkdir()

    assert non_root_path.get_managed_code_dir() == root_path / "subdir" / ".mountaineer"
    with pytest.raises(ValueError):
        non_root_path.get_managed_static_dir()
    with pytest.raises(ValueError):
        non_root_path.get_managed_ssr_dir()


def test_managed_view_paths_get_controller(tmpdir):
    """
    Ensure that we can get the full view's filesystem path from a controller.
    """
    root_path = ManagedViewPath.from_view_root(tmpdir)

    class ExampleController(ControllerBase):
        view_path = "/detail/page.tsx"

        def render(self) -> None:
            pass

    controller_path = root_path.get_controller_view_path(ExampleController())
    assert controller_path == root_path / "detail/page.tsx"
    assert controller_path.is_root_link is False
    assert controller_path.root_link == root_path


def test_clear_managed_artifact_dirs(tmpdir):
    root_path = ManagedViewPath.from_view_root(tmpdir)

    managed_dirs = [
        root_path / ".mountaineer",
        root_path / "app" / "home" / ".mountaineer",
        root_path / "_server",
    ]
    for managed_dir in managed_dirs:
        managed_dir.mkdir(parents=True, exist_ok=True)
        (managed_dir / "artifact.txt").write_text("stale")

    preserved_dir = root_path / "_private"
    preserved_dir.mkdir()
    (preserved_dir / "keep.txt").write_text("keep")

    root_path.clear_managed_artifact_dirs()

    for managed_dir in managed_dirs:
        assert not managed_dir.exists()

    assert preserved_dir.exists()
    assert (preserved_dir / "keep.txt").read_text() == "keep"


def test_copy():
    path = ManagedViewPath.from_view_root("root_view", package_root_link="package_root")
    new_path = path.copy()

    assert id(path) != id(new_path)
    assert str(path.root_link) == str(new_path.root_link)
    assert str(path.package_root_link) == str(new_path.package_root_link)


@pytest.mark.parametrize(
    "package_name, filename",
    [
        ("my-awesome-project", "my_awesome_project.pth"),
        ("MyAwesomeProject", "myawesomeproject.pth"),
    ],
)
def test_resolve_symbolic_links(package_name: str, filename: str):
    with (
        TemporaryDirectory() as site_packages_raw,
        TemporaryDirectory() as package_dir_raw,
    ):
        site_packages_path = Path(site_packages_raw)
        package_dir_path = Path(package_dir_raw)

        # Original code directory
        (package_dir_path / package_name).mkdir()

        # pth files are in txt format and have an explicit link
        # to the root path, not the code package itself
        (site_packages_path / filename).write_text(str(package_dir_path.absolute()))

        with patch("importlib.metadata.distribution") as mock_distribution:
            mock_distribution.return_value.name = package_name
            mock_distribution.return_value.files = [
                site_packages_path / filename,
                site_packages_path / "other_file",
            ]
            mock_distribution.return_value.locate_file.side_effect = lambda x: x

            assert resolve_package_path(package_name) == package_dir_path / package_name


@pytest.mark.parametrize(
    "package_name, egg_info_name",
    [
        (
            "my-awesome-project",
            "my_awesome_project-0.1.0.dist-info",
        ),
        (
            "MyAwesomeProject",
            "MyAwesomeProject-0.1.0.dist-info",
        ),
    ],
)
def test_resolve_dist_links(package_name: str, egg_info_name: str):
    with (
        TemporaryDirectory() as site_packages_raw,
        TemporaryDirectory() as package_dir_raw,
    ):
        site_packages_path = Path(site_packages_raw)
        package_dir_path = Path(package_dir_raw)

        # Original code directory
        (package_dir_path / package_name).mkdir()

        # direct_url.json files are located within the application's egginfo
        # directory within a local venv
        egg_info_path = site_packages_path / egg_info_name
        egg_info_path.mkdir(exist_ok=True)

        (egg_info_path / "direct_url.json").write_text(
            json_dumps(
                {
                    "dir_info": {"editable": True},
                    "url": f"file://{package_dir_path.absolute()}",
                }
            )
        )

        with patch("importlib.metadata.distribution") as mock_distribution:
            mock_distribution.return_value.name = package_name
            mock_distribution.return_value.files = [
                egg_info_path / "direct_url.json",
                site_packages_path / "other_file",
            ]
            mock_distribution.return_value.locate_file.side_effect = lambda x: x

            assert resolve_package_path(package_name) == package_dir_path / package_name


@pytest.mark.parametrize(
    "url,expected_located_path",
    [
        ("file:///home/u/app", "/home/u/app"),
        # Leading characters of the path that also appear in "file://" must be kept
        ("file:///etc/app", "/etc/app"),
        ("file:///fast/x", "/fast/x"),
        ("file:///lib/pkg", "/lib/pkg"),
    ],
)
def test_resolve_dist_links_preserves_path_characters(
    url: str, expected_located_path: str
):
    package_name = "myproject"

    with (
        TemporaryDirectory() as site_packages_raw,
        TemporaryDirectory() as package_dir_raw,
    ):
        site_packages_path = Path(site_packages_raw)
        package_dir_path = Path(package_dir_raw)
        (package_dir_path / package_name).mkdir()

        egg_info_path = site_packages_path / "myproject-0.1.0.dist-info"
        egg_info_path.mkdir()
        (egg_info_path / "direct_url.json").write_text(
            json_dumps({"dir_info": {"editable": True}, "url": url})
        )

        located: list[str] = []

        def locate_file(path):
            # The real location doesn't exist on this machine, so record what was
            # requested and point at a directory that holds the package
            located.append(str(path))
            return package_dir_path

        with patch("importlib.metadata.distribution") as mock_distribution:
            mock_distribution.return_value.name = package_name
            mock_distribution.return_value.files = [
                egg_info_path / "direct_url.json",
            ]
            mock_distribution.return_value.locate_file.side_effect = locate_file

            assert resolve_package_path(package_name) == package_dir_path / package_name

        assert located == [expected_located_path]
