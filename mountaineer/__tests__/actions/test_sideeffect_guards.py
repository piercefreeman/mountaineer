"""
A sideeffect re-runs render() and returns its data, so it has to refuse every
request that the page itself would refuse.

"""

from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from fastapi import (
    BackgroundTasks,
    Depends,
    FastAPI,
    HTTPException,
    Request,
    Response,
    Security,
)
from fastapi.security import SecurityScopes
from fastapi.testclient import TestClient
from starlette.requests import HTTPConnection

from mountaineer.actions.passthrough_dec import passthrough
from mountaineer.actions.sideeffect_dec import sideeffect
from mountaineer.app import AppController
from mountaineer.controller import ControllerBase
from mountaineer.controller_layout import LayoutControllerBase
from mountaineer.render import RenderBase


@pytest.fixture
def view_root(tmp_path: Path) -> Path:
    page_dir = tmp_path / "admin" / "users"
    page_dir.mkdir(parents=True)
    (tmp_path / "admin" / "layout.tsx").write_text("")
    (page_dir / "layout.tsx").write_text("")
    (page_dir / "page.tsx").write_text("")
    return tmp_path


SECRETS = {1: "alice-key", 2: "bob-key"}


class UserRender(RenderBase):
    user_id: int
    secret: str


class EmptyRender(RenderBase):
    pass


def require_admin(request: Request) -> int:
    if request.cookies.get("role") != "admin":
        raise HTTPException(status_code=401, detail="admin only")
    return 99


def post_refresh(
    app: AppController,
    *,
    controller: str = "user_controller",
    action: str = "refresh",
    referer: str = "http://x/admin/users/2",
    admin: bool = False,
):
    client = TestClient(app.app, raise_server_exceptions=False)
    headers = {"referer": referer}
    if admin:
        headers["cookie"] = "role=admin"
    return client.post(f"/internal/api/{controller}/{action}", headers=headers)


def make_user_controller(calls: list[str]):
    class UserController(ControllerBase):
        url = "/admin/users/{user_id}"
        view_path = "/admin/users/page.tsx"

        async def render(self, user_id: int) -> UserRender:
            calls.append("render")
            return UserRender(user_id=user_id, secret=SECRETS[user_id])

        @sideeffect
        async def refresh(self) -> None:
            calls.append("sideeffect")

    return UserController()


def make_admin_layout():
    class AdminLayout(LayoutControllerBase):
        view_path = "/admin/layout.tsx"

        # Clashes with the page's path parameter, so it resolves under an alias
        async def render(self, user_id: int = Depends(require_admin)) -> EmptyRender:
            return EmptyRender()

    return AdminLayout()


@pytest.mark.parametrize("layout_first", [True, False])
@pytest.mark.parametrize("user_id", [1, 2])
def test_layout_guard_blocks_page_sideeffect(
    view_root: Path, layout_first: bool, user_id: int
):
    calls: list[str] = []
    controllers: list[ControllerBase] = [
        make_admin_layout(),
        make_user_controller(calls),
    ]
    app = AppController(view_root=view_root)
    for controller in controllers if layout_first else reversed(controllers):
        app.register(controller)

    referer = f"http://x/admin/users/{user_id}"
    page = TestClient(app.app).get(f"/admin/users/{user_id}")
    assert page.status_code == 401

    response = post_refresh(app, referer=referer)
    assert response.status_code == 401, response.text
    assert SECRETS[user_id] not in response.text
    # Nor may the sideeffect itself have changed any state
    assert calls == []

    response = post_refresh(app, referer=referer, admin=True)
    assert response.status_code == 200, response.text
    # The layout's user_id dependency doesn't replace the page's own parameter
    assert response.json()["sideeffect"] == {
        "user_id": user_id,
        "secret": SECRETS[user_id],
    }
    assert calls == ["sideeffect", "render"]


def test_outer_layout_guard_blocks_nested_layout_sideeffect(view_root: Path):
    """
    Layouts have sideeffects too, and are themselves wrapped by other layouts.

    """
    calls: list[str] = []

    class UsersLayoutRender(RenderBase):
        secret: str

    class UsersLayout(LayoutControllerBase):
        view_path = "/admin/users/layout.tsx"

        async def render(self) -> UsersLayoutRender:
            return UsersLayoutRender(secret="layout-key")

        @sideeffect
        async def refresh(self) -> None:
            calls.append("sideeffect")

    app = AppController(view_root=view_root)
    app.register(make_admin_layout())
    app.register(UsersLayout())
    app.register(make_user_controller([]))

    response = post_refresh(app, controller="users_layout")
    assert response.status_code == 401, response.text
    assert calls == []

    # The outermost guard covers the page through the layout in between
    assert post_refresh(app).status_code == 401

    response = post_refresh(app, controller="users_layout", admin=True)
    assert response.status_code == 200, response.text
    assert response.json()["sideeffect"] == {"secret": "layout-key"}


def test_page_dependency_runs_before_sideeffect_and_again_after(view_root: Path):
    """
    The page's own guard stops the sideeffect before it changes state, while the
    data that render() receives is resolved after that change.

    """
    state = {"count": 0}

    def get_count(_: int = Depends(require_admin)) -> int:
        return state["count"]

    class CountRender(RenderBase):
        count: int

    class CountController(ControllerBase):
        url = "/count"
        view_path = "/admin/users/page.tsx"

        async def render(self, count: int = Depends(get_count)) -> CountRender:
            return CountRender(count=count)

        @sideeffect
        async def refresh(self) -> None:
            state["count"] += 1

    app = AppController(view_root=view_root)
    app.register(CountController())

    kwargs: dict[str, Any] = {
        "controller": "count_controller",
        "referer": "http://x/count",
    }
    assert post_refresh(app, **kwargs).status_code == 401
    assert state["count"] == 0

    response = post_refresh(app, admin=True, **kwargs)
    assert response.status_code == 200, response.text
    assert response.json()["sideeffect"] == {"count": 1}


def test_unmatched_referer_does_not_run_sideeffect(view_root: Path):
    calls: list[str] = []
    app = AppController(view_root=view_root)
    app.register(make_user_controller(calls))

    response = post_refresh(app, referer="http://x/somewhere/else")
    assert response.status_code >= 400
    assert calls == []


def test_sideeffect_honors_dependency_overrides(view_root: Path):
    """
    Overrides registered on the FastAPI app apply to the page, so they need to
    apply to the render() of a sideeffect as well.

    """
    app = AppController(view_root=view_root)
    app.register(make_admin_layout())
    app.register(make_user_controller([]))
    app.app.dependency_overrides[require_admin] = lambda: 1

    assert post_refresh(app).status_code == 200


def test_streaming_passthrough_honors_dependency_overrides(view_root: Path):
    from typing import AsyncIterator

    class StreamController(ControllerBase):
        url = "/stream"
        view_path = "/admin/users/page.tsx"

        async def render(self) -> None:
            return None

        @passthrough
        async def refresh(
            self, admin: int = Depends(require_admin)
        ) -> AsyncIterator[UserRender]:
            yield UserRender(user_id=admin, secret="")

    app = AppController(view_root=view_root)
    app.register(StreamController())
    assert post_refresh(app, controller="stream_controller").status_code == 401

    app.app.dependency_overrides[require_admin] = lambda: 7
    response = post_refresh(app, controller="stream_controller")
    assert response.status_code == 200
    assert '"user_id": 7' in response.text


def test_sideeffect_guard_sees_middleware_state(view_root: Path):
    """
    Guards commonly read what an authentication middleware left on the request.

    """

    def require_state_user(request: Request) -> str:
        assert isinstance(request.app, FastAPI)
        if request.state.user != "admin" or request.user != "admin":
            raise HTTPException(status_code=401)
        # The guard is looking at the page, not at the action's endpoint
        assert request.url.path == "/admin/users/2"
        assert request.method == "GET"
        assert request.path_params == {"user_id": "2"}
        return request.state.user

    class AdminLayout(LayoutControllerBase):
        view_path = "/admin/layout.tsx"

        async def render(self, user: str = Depends(require_state_user)) -> EmptyRender:
            return EmptyRender()

    app = AppController(view_root=view_root)
    app.register(AdminLayout())
    app.register(make_user_controller([]))

    @app.app.middleware("http")
    async def authenticate(request: Request, call_next):
        request.state.user = request.cookies.get("role")
        request.scope["user"] = request.cookies.get("role")
        return await call_next(request)

    assert post_refresh(app).status_code == 401
    response = post_refresh(app, admin=True)
    assert response.status_code == 200, response.text


def test_sideeffect_in_mounted_app(view_root: Path):
    """
    The referer holds the full path, including the prefix the app is mounted on.

    """
    app = AppController(view_root=view_root)
    app.register(make_user_controller([]))
    outer = FastAPI()
    outer.mount("/sub", app.app)

    response = TestClient(outer).post(
        "/sub/internal/api/user_controller/refresh",
        headers={"referer": "http://x/sub/admin/users/2"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["sideeffect"]["user_id"] == 2


def test_layout_guard_with_postponed_annotations(view_root: Path):
    """
    With postponed annotations a layout's signature only holds strings, which are
    meaningless outside of the layout's own module. Its guard still has to be
    recognized, and kept apart from a page parameter of the same name.

    """
    module = ModuleType("postponed_layout")
    exec(
        """
from __future__ import annotations
from typing import Annotated
from fastapi import Depends as Inject, HTTPException, Request as Incoming
from mountaineer.controller_layout import LayoutControllerBase
from mountaineer.render import RenderBase

class PostponedRender(RenderBase):
    viewer: int

def only_admin(request: Incoming) -> int:
    if request.cookies.get("role") != "admin":
        raise HTTPException(status_code=401)
    return 99

seen = []

class AdminLayout(LayoutControllerBase):
    view_path = "/admin/layout.tsx"

    async def render(
        self, user_id: Annotated[int, Inject(only_admin)]
    ) -> PostponedRender:
        seen.append(user_id)
        return PostponedRender(viewer=user_id)

# The class isn't under test here, only how its parameters are resolved
AdminLayout.render.__annotations__["return"] = PostponedRender
""",
        module.__dict__,
    )

    app = AppController(view_root=view_root)
    app.register(module.AdminLayout())
    app.register(make_user_controller([]))

    assert TestClient(app.app).get("/admin/users/2").status_code == 401
    assert post_refresh(app).status_code == 401

    response = post_refresh(app, admin=True)
    assert response.status_code == 200, response.text
    assert response.json()["sideeffect"]["user_id"] == 2


def test_layout_guard_with_special_parameters(view_root: Path):
    """
    A guard can use every parameter that FastAPI injects by type on a page load.

    """

    def guard(
        connection: HTTPConnection, response: Response, tasks: BackgroundTasks
    ) -> None:
        response.headers["x-guard"] = "1"
        tasks.add_task(lambda: None)
        if connection.cookies.get("role") != "admin":
            raise HTTPException(status_code=401)

    class AdminLayout(LayoutControllerBase):
        view_path = "/admin/layout.tsx"

        async def render(self, _guard: None = Depends(guard)) -> EmptyRender:
            return EmptyRender()

    app = AppController(view_root=view_root)
    app.register(AdminLayout())
    app.register(make_user_controller([]))

    assert post_refresh(app).status_code == 401
    response = post_refresh(app, admin=True)
    assert response.status_code == 200, response.text


@pytest.mark.parametrize(
    "granted, expected_status",
    [({"read", "write"}, 200), ({"read"}, 403), ({"write"}, 403), (set(), 403)],
)
def test_layout_guard_with_security_scopes(
    view_root: Path, granted: set[str], expected_status: int
):
    """
    The same dependency is checked for each set of scopes it's required with, also
    when it has already been resolved for another.

    """

    def require_scopes(security_scopes: SecurityScopes) -> None:
        if not granted.issuperset(security_scopes.scopes):
            raise HTTPException(status_code=403)

    def nested(_: None = Depends(require_scopes)) -> None:
        pass

    class AdminLayout(LayoutControllerBase):
        view_path = "/admin/layout.tsx"

        async def render(
            self,
            _any: None = Depends(require_scopes),
            _read: None = Security(require_scopes, scopes=["read"]),
            _write: None = Security(nested, scopes=["write"]),
        ) -> EmptyRender:
            return EmptyRender()

    app = AppController(view_root=view_root)
    app.register(AdminLayout())
    app.register(make_user_controller([]))

    assert post_refresh(app).status_code == expected_status


def render_guard(request: Request) -> str:
    if request.cookies.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Forbidden")
    return "admin"


class ReportRender(RenderBase):
    public_value: str
    viewer: str


def test_experimental_render_reload_keeps_assigned_guard(view_root: Path):
    class ReportController(ControllerBase):
        url = "/report"
        view_path = "/admin/users/page.tsx"

        def render(self, request: Request) -> ReportRender:
            _user = render_guard(request)
            public_value = "data"
            viewer = "someone"
            return ReportRender(public_value=public_value, viewer=viewer)

        @sideeffect(
            reload=(ReportRender.public_value,),
            experimental_render_reload=True,
        )
        def refresh(self) -> None:
            pass

    app = AppController(view_root=view_root)
    app.register(ReportController())

    kwargs: dict[str, Any] = {
        "controller": "report_controller",
        "referer": "http://x/report",
    }
    assert post_refresh(app, **kwargs).status_code == 403
    response = post_refresh(app, admin=True, **kwargs)
    assert response.status_code == 200, response.text
    assert response.json() == {"sideeffect": {"public_value": "data"}}
