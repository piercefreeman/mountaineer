from pathlib import Path
from typing import Annotated

import pytest
from fastapi import Cookie, Depends, Header, HTTPException
from fastapi.testclient import TestClient

from mountaineer.app import AppController
from mountaineer.controller import ControllerBase
from mountaineer.controller_layout import LayoutControllerBase
from mountaineer.frontend import FrontendEntry
from mountaineer.render import RenderBase


class ExampleLayoutController(LayoutControllerBase):
    view_path = "/test.tsx"

    async def render(self) -> None:
        pass


@pytest.mark.asyncio
async def test_disallows_direct_rendering():
    """
    Layouts can't be rendered directly. They're intended for use
    only as pages wrappers.

    """
    layout_controller = ExampleLayoutController()

    with pytest.raises(NotImplementedError):
        await layout_controller._generate_html(global_metadata={})

    with pytest.raises(NotImplementedError):
        layout_controller._generate_ssr_html({})


def test_layout_registration():
    """
    Layout controllers must register with the AppController for them
    to be used by client render controllers.

    """
    app_controller = AppController(view_root=Path(""))
    layout_controller = ExampleLayoutController()

    app_controller.register(layout_controller)
    assert len(app_controller.graph.controllers) == 1

    assert app_controller.graph.controllers[0].controller == layout_controller


def build_guarded_account_app(tmp_path: Path, *, page_first: bool, annotated: bool):
    """
    A layout that resolves "the current user" through a dependency, wrapping a
    page whose path parameter happens to share the dependency's name.

    """
    view_root = tmp_path / "views"
    (view_root / "account" / "team").mkdir(parents=True)
    (view_root / "account" / "layout.tsx").write_text("export default () => null;")
    (view_root / "account" / "team" / "page.tsx").write_text(
        "export default () => null;"
    )

    tokens = {"admin-token": 1, "member-token": 7}

    def require_user(authorization: str | None = Header(None)) -> int:
        if authorization not in tokens:
            raise HTTPException(status_code=401)
        return tokens[authorization]

    class AccountRender(RenderBase):
        current_user_id: int

    class TeamRender(RenderBase):
        member_id: int

    if annotated:

        class AccountLayout(LayoutControllerBase):
            view_path = "/account/layout.tsx"

            def render(
                self, user_id: Annotated[int, Depends(require_user)]
            ) -> AccountRender:
                return AccountRender(current_user_id=user_id)

    else:

        class AccountLayout(LayoutControllerBase):  # type: ignore[no-redef]
            view_path = "/account/layout.tsx"

            def render(self, user_id: int = Depends(require_user)) -> AccountRender:
                return AccountRender(current_user_id=user_id)

    class TeamPage(ControllerBase):
        url = "/account/team/{user_id}"
        view_path = "/account/team/page.tsx"

        def render(self, user_id: int) -> TeamRender:
            return TeamRender(member_id=user_id)

    app = AppController(view_root=view_root)
    controllers = [AccountLayout(), TeamPage()]
    for controller in reversed(controllers) if page_first else controllers:
        app.register(controller)
    for definition in app.graph.controllers:
        definition.frontend = FrontendEntry(
            server_script="var SSR = {x: () => ''};",
            client_imports=("/static/page.js",),
        )
    return app


@pytest.mark.parametrize("page_first", [False, True])
@pytest.mark.parametrize("annotated", [False, True])
def test_page_path_param_does_not_replace_layout_dependency(
    tmp_path: Path, page_first: bool, annotated: bool
):
    """
    A layout's dependencies are resolved in isolation from the page. A page
    parameter that shares a name with a layout dependency must not stand in
    for it, otherwise a path value like /account/team/1 would bypass the
    layout's auth guard and render user 1's layout data.

    """
    app = build_guarded_account_app(
        tmp_path, page_first=page_first, annotated=annotated
    )
    navigate = {"X-Mountaineer-Navigate": "1"}

    with TestClient(app.app) as client:
        anonymous = client.get("/account/team/1", headers=navigate)
        member = client.get(
            "/account/team/1",
            headers={**navigate, "Authorization": "member-token"},
        )

    # The layout's guard still runs for anonymous callers
    assert anonymous.status_code == 401

    # The layout sees the authenticated user, the page sees the path value
    assert member.status_code == 200
    server_data = member.json()["server_data"]
    assert server_data["AccountLayout"]["current_user_id"] == 7
    assert server_data["TeamPage"]["member_id"] == 1


def test_shared_dependency_is_resolved_once(tmp_path: Path):
    """
    A layout and page that declare the same dependency under the same name
    keep sharing one resolved value.

    """
    view_root = tmp_path / "views"
    (view_root / "account" / "home").mkdir(parents=True)
    (view_root / "account" / "layout.tsx").write_text("export default () => null;")
    (view_root / "account" / "home" / "page.tsx").write_text(
        "export default () => null;"
    )

    calls: list[str] = []

    def require_user(authorization: str = Header()) -> str:
        calls.append(authorization)
        return authorization

    class NameRender(RenderBase):
        name: str

    class SharedLayout(LayoutControllerBase):
        view_path = "/account/layout.tsx"

        def render(self, user: str = Depends(require_user)) -> NameRender:
            return NameRender(name=user)

    class SharedPage(ControllerBase):
        url = "/account/home"
        view_path = "/account/home/page.tsx"

        def render(self, user: str = Depends(require_user)) -> NameRender:
            return NameRender(name=user)

    app = AppController(view_root=view_root)
    app.register(SharedLayout())
    app.register(SharedPage())
    for definition in app.graph.controllers:
        definition.frontend = FrontendEntry(
            server_script="var SSR = {x: () => ''};",
            client_imports=("/static/page.js",),
        )

    with TestClient(app.app) as client:
        response = client.get(
            "/account/home",
            headers={"X-Mountaineer-Navigate": "1", "Authorization": "casey"},
        )

    server_data = response.json()["server_data"]
    assert server_data["SharedLayout"]["name"] == "casey"
    assert server_data["SharedPage"]["name"] == "casey"
    assert calls == ["casey"]


def test_page_path_param_conflicting_with_layout_request_field_is_rejected(
    tmp_path: Path,
):
    """
    A layout that reads a value from a cookie can't silently receive a page's
    path value of the same name instead. Registration fails so the clash is
    fixed by renaming one of them.

    """
    view_root = tmp_path / "views"
    (view_root / "reset" / "confirm").mkdir(parents=True)
    (view_root / "reset" / "layout.tsx").write_text("export default () => null;")
    (view_root / "reset" / "confirm" / "page.tsx").write_text(
        "export default () => null;"
    )

    class CookieLayout(LayoutControllerBase):
        view_path = "/reset/layout.tsx"

        def render(self, token: str = Cookie()) -> None:
            return None

    class TokenPage(ControllerBase):
        url = "/reset/{token}"
        view_path = "/reset/confirm/page.tsx"

        def render(self, token: str) -> None:
            return None

    app = AppController(view_root=view_root)
    app.register(CookieLayout())
    with pytest.raises(TypeError, match="Duplicate parameter token"):
        app.register(TokenPage())


@pytest.mark.parametrize("page_first", [False, True])
def test_layout_guard_applies_through_symlinked_view_root(
    tmp_path: Path, page_first: bool
):
    """
    Deployments often reach the views through a symlink, like a `current`
    link to the active release. The layout controller must still wrap its
    pages there, otherwise its dependencies (and any auth guard among them)
    silently stop running.

    """
    release_root = tmp_path / "releases" / "42"
    real_view_root = release_root / "views"
    (real_view_root / "admin" / "exports").mkdir(parents=True)
    (real_view_root / "admin" / "layout.tsx").write_text("export default () => null;")
    (real_view_root / "admin" / "exports" / "page.tsx").write_text(
        "export default () => null;"
    )
    try:
        (tmp_path / "current").symlink_to(release_root, target_is_directory=True)
    except OSError:
        pytest.skip("Symlinks are not available on this platform")

    def require_admin(authorization: str | None = Header(None)) -> str:
        if authorization != "admin-token":
            raise HTTPException(status_code=403)
        return "admin"

    class AdminRender(RenderBase):
        role: str

    class ExportsRender(RenderBase):
        job_id: str

    class AdminLayout(LayoutControllerBase):
        view_path = "/admin/layout.tsx"

        def render(self, role: str = Depends(require_admin)) -> AdminRender:
            return AdminRender(role=role)

    class ExportsPage(ControllerBase):
        url = "/admin/exports"
        view_path = "/admin/exports/page.tsx"

        def render(self) -> ExportsRender:
            return ExportsRender(job_id="export-job")

    app = AppController(view_root=tmp_path / "current" / "views")
    controllers = [AdminLayout(), ExportsPage()]
    for controller in reversed(controllers) if page_first else controllers:
        app.register(controller)
    for definition in app.graph.controllers:
        definition.frontend = FrontendEntry(
            server_script="var SSR = {x: () => ''};",
            client_imports=("/static/page.js",),
        )
    navigate = {"X-Mountaineer-Navigate": "1"}

    with TestClient(app.app) as client:
        anonymous = client.get("/admin/exports", headers=navigate)
        admin = client.get(
            "/admin/exports",
            headers={**navigate, "Authorization": "admin-token"},
        )

    assert anonymous.status_code == 403
    assert "export-job" not in anonymous.text

    assert admin.status_code == 200
    server_data = admin.json()["server_data"]
    assert server_data["AdminLayout"]["role"] == "admin"
    assert server_data["ExportsPage"]["job_id"] == "export-job"
