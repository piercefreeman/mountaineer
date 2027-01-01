"""
A guard is a dependency that refuses a request. FastAPI runs the guards of a page
load and of a regular action. Mountaineer resolves dependencies itself for the
page behind a sideeffect and for a streaming passthrough, and there it has to
refuse every request that FastAPI would.

"""

from pathlib import Path
from types import ModuleType
from typing import Annotated, AsyncIterator

import pytest
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

from mountaineer.actions.passthrough_dec import passthrough
from mountaineer.actions.sideeffect_dec import sideeffect
from mountaineer.app import AppController
from mountaineer.controller import ControllerBase
from mountaineer.controller_layout import LayoutControllerBase
from mountaineer.dependencies import get_function_dependencies
from mountaineer.frontend import FrontendEntry
from mountaineer.render import RenderBase


@pytest.fixture
def view_root(tmp_path: Path) -> Path:
    (tmp_path / "page.tsx").write_text("")
    return tmp_path


@pytest.fixture
def org_view_root(tmp_path: Path) -> Path:
    (tmp_path / "orgs").mkdir()
    (tmp_path / "orgs" / "layout.tsx").write_text("")
    (tmp_path / "orgs" / "page.tsx").write_text("")
    return tmp_path


class SecretRender(RenderBase):
    secret: str


def authed_request(request: Request) -> Request:
    if request.cookies.get("session") != "valid":
        raise HTTPException(status_code=401, detail="sign in")
    return request


def require_admin(request: Request) -> None:
    if request.cookies.get("role") != "admin":
        raise HTTPException(status_code=403, detail="admin only")


# The guard sits on a parameter called `request`, which the request itself must
# not be handed to in place of running the guard.
AuthedRequest = Annotated[Request, Depends(authed_request)]


def viewer(request: AuthedRequest) -> str:
    return request.cookies["session"]


def postponed_module(name: str) -> ModuleType:
    """
    A dependency module with postponed annotations, where one annotation names
    a type that only exists for the type checker.

    """
    module = ModuleType(name)
    module.__dict__["require_admin"] = require_admin
    exec(
        """
from __future__ import annotations
from typing import TYPE_CHECKING, Annotated
from fastapi import Depends

if TYPE_CHECKING:
    from somewhere import Audit

def audited(_admin: Annotated[None, Depends(require_admin)] = None) -> Audit:
    return "audited"

def untyped(value: Audit = None) -> str:
    return "untyped"
""",
        module.__dict__,
    )
    return module


POSTPONED = postponed_module("postponed_guards")


def make_app(view_root: Path, guard, calls: list[str]) -> AppController:
    class PageController(ControllerBase):
        url = "/page"
        view_path = "/page.tsx"

        def render(self, _guard=Depends(guard)) -> SecretRender:
            return SecretRender(secret="S")

        @sideeffect
        def act(self) -> None:
            calls.append("sideeffect")

        @passthrough
        def fetch(self, _guard=Depends(guard)) -> SecretRender:
            calls.append("passthrough")
            return SecretRender(secret="S")

        @passthrough
        async def stream(self, _guard=Depends(guard)) -> AsyncIterator[SecretRender]:
            calls.append("stream")
            yield SecretRender(secret="S")

    app = AppController(view_root=view_root)
    app.register(PageController())
    for definition in app.graph.controllers:
        definition.frontend = FrontendEntry(
            server_script="var SSR = {x: () => '<main></main>'};",
            client_imports=("/static/page.js",),
        )
    return app


GUARDS = {
    "request-named": (viewer, 401, "session=valid"),
    "request-named, nested": (
        lambda name=Depends(viewer): name,
        401,
        "session=valid",
    ),
    "postponed annotations": (POSTPONED.audited, 403, "role=admin"),
}


@pytest.mark.parametrize("guard_name", GUARDS)
def test_every_route_refuses_what_the_page_refuses(view_root: Path, guard_name: str):
    guard, refusal, cookie = GUARDS[guard_name]
    calls: list[str] = []
    app = make_app(view_root, guard, calls)
    client = TestClient(app.app)
    actions = "/internal/api/page_controller"
    referer = {"referer": "http://testserver/page"}

    # FastAPI decides what the guard refuses...
    assert client.get("/page").status_code == refusal
    assert client.post(f"{actions}/fetch").status_code == refusal

    # ...and the routes that we resolve ourselves agree with it.
    response = client.post(f"{actions}/act", headers=referer)
    assert response.status_code == refusal, response.text
    assert "S" not in response.json().get("sideeffect", {}).values()

    response = client.post(f"{actions}/stream")
    assert response.status_code == refusal, response.text
    assert calls == []

    # The same routes serve whoever the guard lets through.
    allowed = {"cookie": cookie}
    assert client.get("/page", headers=allowed).status_code == 200
    response = client.post(f"{actions}/act", headers={**referer, **allowed})
    assert response.status_code == 200, response.text
    assert response.json()["sideeffect"] == {"secret": "S"}
    response = client.post(f"{actions}/stream", headers=allowed)
    assert response.status_code == 200, response.text
    assert '"secret": "S"' in response.text
    assert calls == ["sideeffect", "stream"]


@pytest.mark.asyncio
async def test_annotation_that_cannot_be_evaluated_is_an_error():
    """
    We can't tell whether such a parameter declares a dependency, so its
    default isn't a safe answer.

    """
    with pytest.raises(TypeError, match="Audit"):
        async with get_function_dependencies(callable=POSTPONED.untyped):
            pass


def test_streaming_passthrough_with_postponed_annotations(view_root: Path):
    """
    The guard of a streaming passthrough is found in a module whose annotations
    are all strings, and that module's other types still reach FastAPI.

    """
    module = postponed_module("postponed_controller")
    module.__dict__["calls"] = calls = []
    exec(
        """
from typing import AsyncIterator
from mountaineer.actions.passthrough_dec import passthrough
from mountaineer.controller import ControllerBase
from mountaineer.controller_layout import LayoutControllerBase
from mountaineer.render import RenderBase

class Row(RenderBase):
    value: int

class StreamController(ControllerBase):
    url = "/stream"
    view_path = "/page.tsx"

    def render(self) -> None:
        return None

    @passthrough
    async def rows(
        self,
        start: int,
        _admin: Annotated[None, Depends(require_admin)] = None,
    ) -> AsyncIterator[Row]:
        calls.append(start)
        yield Row(value=start)
""",
        module.__dict__,
    )

    app = AppController(view_root=view_root)
    app.register(module.StreamController())
    client = TestClient(app.app)
    url = "/internal/api/stream_controller/rows"

    assert client.post(url, params={"start": 4}).status_code == 403
    assert calls == []

    response = client.post(url, params={"start": 4}, headers={"cookie": "role=admin"})
    assert response.status_code == 200, response.text
    assert '"value": 4' in response.text
    # As in FastAPI, the guard comes before the report of an invalid parameter
    assert client.post(url, params={"start": "x"}).status_code == 403
    response = client.post(url, params={"start": "x"}, headers={"cookie": "role=admin"})
    assert response.status_code == 422
    assert calls == [4]


ORG_KEYS = {1: "key-1", 2: "key-2"}


class OrgRender(RenderBase):
    org_id: int
    key: str


class ShellRender(RenderBase):
    pass


def require_member(org_id: int, request: Request) -> int:
    if request.cookies.get("member_of") != str(org_id):
        raise HTTPException(status_code=403, detail="not a member")
    return org_id


def make_org_app(view_root: Path, keys: dict[int, str], url: str) -> AppController:
    class OrgLayout(LayoutControllerBase):
        view_path = "/orgs/layout.tsx"

        # A layout's sideeffect is guarded by the layout and the ones above it
        def render(self, _member: int = Depends(require_member)) -> ShellRender:
            return ShellRender()

        @sideeffect
        def archive(self, org_id: int) -> None:
            keys[org_id] = "archived"

    class OrgController(ControllerBase):
        view_path = "/orgs/page.tsx"

        def render(self, member: int = Depends(require_member)) -> OrgRender:
            return OrgRender(org_id=member, key=keys[member])

        @sideeffect
        def rotate_key(self, org_id: int) -> None:
            keys[org_id] = "rotated"

        @sideeffect
        def rename(self, name: str) -> None:
            keys[0] = name

    OrgController.url = url
    app = AppController(view_root=view_root)
    app.register(OrgLayout())
    app.register(OrgController())
    return app


@pytest.mark.parametrize(
    "url,page",
    [
        # The org that the guard checks is in the path of the page...
        ("/orgs/{org_id}/settings", "/orgs/{}/settings"),
        # ...or in its query string
        ("/orgs/settings", "/orgs/settings?tab=keys&org_id={}"),
    ],
)
@pytest.mark.parametrize(
    "controller,action",
    [("org_controller", "rotate_key"), ("org_layout", "archive")],
)
@pytest.mark.parametrize("mounted", [False, True])
def test_page_guard_checks_what_the_sideeffect_acts_on(
    org_view_root: Path,
    url: str,
    page: str,
    controller: str,
    action: str,
    mounted: bool,
):
    """
    The caller picks the Referer, so a member of one org can name its page while
    calling the sideeffect for another org.

    """
    keys = dict(ORG_KEYS)
    app = make_org_app(org_view_root, keys, url)
    prefix = ""
    server = app.app
    if mounted:
        prefix = "/console"
        server = FastAPI()
        server.mount(prefix, app.app)
    client = TestClient(server)
    member_of_1 = {"cookie": "member_of=1"}
    action_url = f"{prefix}/internal/api/{controller}/{action}"

    response = client.post(
        action_url,
        params={"org_id": 2},
        headers={**member_of_1, "referer": f"http://x{prefix}{page.format(1)}"},
    )
    assert response.status_code == 403, response.text
    assert keys == ORG_KEYS

    # Their own org is theirs to change, also from the page of another
    response = client.post(
        action_url,
        params={"org_id": 1},
        headers={**member_of_1, "referer": f"http://x{prefix}{page.format(2)}"},
    )
    assert response.status_code == 200, response.text
    assert keys[1] != ORG_KEYS[1]
    assert keys[2] == ORG_KEYS[2]
    if controller == "org_controller":
        assert response.json()["sideeffect"] == {"org_id": 1, "key": "rotated"}


def test_arguments_with_other_names_leave_the_page_alone(org_view_root: Path):
    keys = dict(ORG_KEYS)
    app = make_org_app(org_view_root, keys, "/orgs/{org_id}/settings")
    client = TestClient(app.app)

    response = client.post(
        "/internal/api/org_controller/rename",
        params={"name": "a/b"},
        headers={"cookie": "member_of=1", "referer": "http://x/orgs/1/settings"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["sideeffect"] == {"org_id": 1, "key": "key-1"}
    assert keys[0] == "a/b"


def test_argument_that_fits_no_page_is_refused(org_view_root: Path):
    """
    With no page to resolve the guards of, there is nothing that says the
    caller may run the sideeffect.

    """
    keys = dict(ORG_KEYS)

    class FileController(ControllerBase):
        url = "/files/{name}"
        view_path = "/orgs/page.tsx"

        def render(self, name: str) -> None:
            return None

        @sideeffect
        def remove(self, name: str) -> None:
            keys.pop(1)

    app = AppController(view_root=org_view_root)
    app.register(FileController())
    response = TestClient(app.app).post(
        "/internal/api/file_controller/remove",
        params={"name": "a/b"},
        headers={"referer": "http://x/files/a"},
    )
    assert response.status_code == 400, response.text
    assert keys == ORG_KEYS
