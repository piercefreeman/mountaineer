from pathlib import Path

import pytest

from mountaineer.app import AppController
from mountaineer.controller import ControllerBase
from mountaineer.graph.app_graph import ControllerDefinition


class AccountPage(ControllerBase):
    url = "/settings/account"
    view_path = "/app/settings/account/page.tsx"

    def render(self) -> None:
        pass


class HomePage(ControllerBase):
    url = "/"
    view_path = "/app/home/page.tsx"

    def render(self) -> None:
        pass


class ReportsPage(ControllerBase):
    url = "/reports"
    view_path = "/app/reports/page.tsx"

    def render(self) -> None:
        pass


@pytest.fixture
def app(tmp_path: Path) -> AppController:
    """
    A views folder with error.tsx files at several levels, including one in a
    folder that has no layout of its own.

    """
    view_root = tmp_path / "views"
    for relative in (
        "app/layout.tsx",
        "app/error.tsx",
        "app/settings/layout.tsx",
        "app/settings/error.tsx",
        "app/settings/account/page.tsx",
        "app/home/page.tsx",
        "app/reports/error.tsx",
        "app/reports/page.tsx",
    ):
        path = view_root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("export default () => null;")

    app = AppController(view_root=view_root)
    app.register(AccountPage())
    app.register(HomePage())
    app.register(ReportsPage())
    return app


def describe(app: AppController, definition: ControllerDefinition) -> list[str]:
    root = app._view_root.resolve()
    return [
        f"{'error ' if frame.error else ''}{frame.path.relative_to(root)}"
        for frame in definition.get_entry_frames()
    ]


def test_each_error_tsx_sits_just_inside_its_folders_layout(app: AppController):
    [account] = app.graph.get_definitions_for_cls(AccountPage)
    assert describe(app, account) == [
        "app/layout.tsx",
        "error app/error.tsx",
        "app/settings/layout.tsx",
        "error app/settings/error.tsx",
        "app/settings/account/page.tsx",
    ]


def test_only_error_tsx_files_above_a_page_cover_it(app: AppController):
    [home] = app.graph.get_definitions_for_cls(HomePage)
    assert describe(app, home) == [
        "app/layout.tsx",
        "error app/error.tsx",
        "app/home/page.tsx",
    ]


def test_error_tsx_in_a_folder_without_a_layout_wraps_the_page(app: AppController):
    [reports] = app.graph.get_definitions_for_cls(ReportsPage)
    assert describe(app, reports) == [
        "app/layout.tsx",
        "error app/error.tsx",
        "error app/reports/error.tsx",
        "app/reports/page.tsx",
    ]


def test_a_layouts_own_error_tsx_doesnt_wrap_that_layout(app: AppController):
    [settings_layout] = [
        definition
        for definition in app.graph.controllers
        if definition.view_path.as_posix().endswith("app/settings/layout.tsx")
    ]
    assert describe(app, settings_layout) == [
        "app/layout.tsx",
        "error app/error.tsx",
        "app/settings/layout.tsx",
    ]
