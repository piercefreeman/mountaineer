"""
Every route of a Mountaineer app runs its dependencies through our own resolver.
To the client this has to be indistinguishable from FastAPI running them.

"""

import threading
from json import loads as json_loads
from pathlib import Path
from typing import Annotated, Any, AsyncIterator

import pytest
from fastapi import (
    BackgroundTasks,
    Body,
    Cookie,
    Depends,
    FastAPI,
    Header,
    HTTPException,
    Query,
    Request,
    Response,
    Security,
)
from fastapi.security import OAuth2PasswordBearer, SecurityScopes
from fastapi.testclient import TestClient
from mountaineer_di import Depends as MountaineerDepends
from pydantic import BaseModel

from mountaineer.actions.passthrough_dec import passthrough
from mountaineer.actions.sideeffect_dec import sideeffect
from mountaineer.app import AppController
from mountaineer.controller import ControllerBase
from mountaineer.frontend import FrontendEntry
from mountaineer.render import RenderBase


@pytest.fixture
def view_root(tmp_path: Path) -> Path:
    (tmp_path / "page.tsx").write_text("")
    return tmp_path


class Echo(RenderBase):
    value: Any


class Filters(BaseModel):
    tag: str
    limit: int = 10


class Item(BaseModel):
    name: str


oauth2 = OAuth2PasswordBearer(tokenUrl="token", scopes={"items": "Read items"})


def query_value(q: int, page: int = Query(1, ge=1)) -> list[int]:
    return [q, page]


def header_value(
    x_token: str = Header(), accept_language: Annotated[str | None, Header()] = None
) -> list[str | None]:
    return [x_token, accept_language]


def cookie_value(session: Annotated[str, Cookie()]) -> str:
    return session


def aliased_value(tags: list[str] = Query(default=[], alias="tag")) -> list[str]:
    return tags


def body_value(filters: Filters, note: str = Body("none")) -> list[Any]:
    return [filters.tag, filters.limit, note]


def nested_value(
    values: list[int] = Depends(query_value),
    token: list[str | None] = Depends(header_value),
) -> list[Any]:
    return [values, token]


def request_value(request: Request, item_id: int | None = None) -> list[Any]:
    return [request.method, request.url.path.rsplit("/", 1)[-1], item_id]


class Pagination:
    def __init__(self, offset: int = 0, limit: int = Query(20, le=100)):
        self.offset = offset
        self.limit = limit


def class_value(pagination: Pagination = Depends()) -> list[int]:
    return [pagination.offset, pagination.limit]


def scoped_value(
    scopes: SecurityScopes, token: Annotated[str, Depends(oauth2)]
) -> list[Any]:
    if token != "secret":
        raise HTTPException(status_code=403, detail="bad token")
    return [token, scopes.scopes]


def secured_value(value: list[Any] = Security(scoped_value, scopes=["items"])) -> Any:
    return value


def make_app(view_root: Path, dependency: Any) -> AppController:
    class ItemsController(ControllerBase):
        url = "/items"
        view_path = "/page.tsx"

        def render(self, value: Any = Depends(dependency)) -> Echo:
            return Echo(value=value)

        @passthrough
        def call(self, value: Any = Depends(dependency)) -> Echo:
            return Echo(value=value)

        @passthrough
        def create(self, item: Item, value: Any = Depends(dependency)) -> Echo:
            return Echo(value=[item.name, value])

        @sideeffect
        def update(self, value: Any = Depends(dependency)) -> Echo:
            return Echo(value=value)

        @passthrough
        async def stream(self, value: Any = Depends(dependency)) -> AsyncIterator[Echo]:
            yield Echo(value=value)

    app = AppController(view_root=view_root)
    app.register(ItemsController())
    for definition in app.graph.controllers:
        definition.frontend = FrontendEntry(
            server_script="var SSR = {x: () => '<main></main>'};",
            client_imports=("/static/page.js",),
        )
    return app


def make_fastapi_app(dependency: Any) -> FastAPI:
    """
    The same endpoints on FastAPI alone, as the behavior to compare with.

    """
    app = FastAPI()

    @app.post("/call")
    def call(value: Any = Depends(dependency)) -> Any:
        return {"value": value}

    @app.post("/create")
    def create(item: Item, value: Any = Depends(dependency)) -> Any:
        return {"value": [item.name, value]}

    return app


REQUESTS: dict[str, dict[str, Any]] = {
    "empty": {},
    "query": {"params": {"q": "3", "page": "2"}},
    "query, invalid": {"params": {"q": "x", "page": "0"}},
    "query, repeated": {"params": [("q", "1"), ("tag", "a"), ("tag", "b")]},
    "query, optional": {"params": {"q": "5", "item_id": "9", "offset": "4"}},
    "query, out of range": {"params": {"limit": "500"}},
    "headers": {"headers": {"X-Token": "t", "Accept-Language": "nl"}},
    "headers and query": {"params": {"q": "1"}, "headers": {"x-token": "t"}},
    "cookie": {"headers": {"cookie": "session=abc"}},
    "bearer": {"headers": {"Authorization": "Bearer secret"}},
    "bearer, refused": {"headers": {"Authorization": "Bearer other"}},
    "body": {"json": {"filters": {"tag": "a", "limit": 2}, "note": "n"}},
    "body, defaults": {"json": {"filters": {"tag": "a"}}},
    "body, invalid": {"json": {"filters": {"limit": "many"}}},
    "body with item": {
        "json": {"item": {"name": "i"}, "filters": {"tag": "a"}, "note": "n"}
    },
    "item": {"json": {"name": "i"}, "params": {"q": "1"}},
    "item, signed in": {
        "json": {"name": "i"},
        "params": {"q": "1"},
        "headers": {
            "X-Token": "t",
            "cookie": "session=abc",
            "Authorization": "Bearer secret",
        },
    },
    "item, embedded": {"json": {"item": {"name": "i"}}, "params": {"q": "1"}},
}

DEPENDENCIES = [
    query_value,
    header_value,
    cookie_value,
    aliased_value,
    body_value,
    nested_value,
    request_value,
    class_value,
    secured_value,
]


@pytest.mark.parametrize("dependency", DEPENDENCIES, ids=lambda fn: fn.__name__)
@pytest.mark.parametrize("action", ["call", "create"])
def test_actions_answer_like_fastapi(view_root: Path, dependency: Any, action: str):
    ours = TestClient(make_app(view_root, dependency).app)
    theirs = TestClient(make_fastapi_app(dependency))

    accepted = 0
    for name, request in REQUESTS.items():
        expected = theirs.post(f"/{action}", **request)
        response = ours.post(f"/internal/api/items_controller/{action}", **request)
        assert response.status_code == expected.status_code, (name, response.text)
        if expected.status_code == 200:
            accepted += 1
            assert response.json()["passthrough"] == expected.json(), name
        elif expected.status_code == 422:
            # Mountaineer has its own format for the same validation errors
            assert [error["location"] for error in response.json()["errors"]] == [
                error["loc"] for error in expected.json()["detail"]
            ], name
        else:
            assert response.json() == expected.json(), name
    # The comparison covers a request that the dependency serves
    assert accepted > 0


@pytest.mark.parametrize("dependency", DEPENDENCIES, ids=lambda fn: fn.__name__)
def test_actions_are_documented_like_fastapi(view_root: Path, dependency: Any):
    ours = make_app(view_root, dependency).app.openapi()
    theirs = make_fastapi_app(dependency).openapi()

    for action in ("call", "create"):
        operation = ours["paths"][f"/internal/api/items_controller/{action}"]["post"]
        expected = theirs["paths"][f"/{action}"]["post"]
        for part in ("parameters", "security"):
            assert operation.get(part) == expected.get(part), (action, part)
        assert ("requestBody" in operation) == ("requestBody" in expected)
    assert ours["components"].get("securitySchemes") == theirs["components"].get(
        "securitySchemes"
    )


@pytest.mark.parametrize(
    "dependency,request_args,value",
    [
        (query_value, {"params": {"q": "3"}}, [3, 1]),
        (nested_value, {"params": {"q": "3"}, "headers": {"x-token": "t"}}, None),
        (cookie_value, {"headers": {"cookie": "session=abc"}}, "abc"),
        (secured_value, {"headers": {"Authorization": "Bearer secret"}}, None),
    ],
    ids=lambda value: getattr(value, "__name__", None),
)
def test_every_kind_of_route_resolves_the_dependency(
    view_root: Path, dependency: Any, request_args: dict[str, Any], value: Any
):
    client = TestClient(make_app(view_root, dependency).app)
    actions = "/internal/api/items_controller"
    headers = request_args.get("headers", {})
    params = request_args.get("params", {})

    called = client.post(f"{actions}/call", **request_args)
    assert called.status_code == 200, called.text
    expected = called.json()["passthrough"]["value"]
    if value is not None:
        assert expected == value

    page = client.get(
        "/items", params=params, headers={**headers, "X-Mountaineer-Navigate": "1"}
    )
    assert page.status_code == 200, page.text
    assert page.json()["server_data"]["ItemsController"]["value"] == expected

    query = "&".join(f"{key}={item}" for key, item in params.items())
    updated = client.post(
        f"{actions}/update",
        params=params,
        headers={**headers, "referer": f"http://testserver/items?{query}"},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json() == {
        "sideeffect": {"value": expected},
        "passthrough": {"value": expected},
    }

    streamed = client.post(f"{actions}/stream", **request_args)
    assert streamed.status_code == 200, streamed.text
    assert json_loads(streamed.text.removeprefix("data: ")) == {
        "passthrough": {"value": expected}
    }

    # Nor does any of them serve a request that the dependency can't be resolved for
    assert client.get("/items").status_code == called_without(client, actions, "call")
    assert called_without(client, actions, "stream") == called_without(
        client, actions, "call"
    )


def called_without(client: TestClient, actions: str, action: str) -> int:
    return client.post(f"{actions}/{action}").status_code


def test_dependencies_are_run_by_our_resolver(view_root: Path):
    """
    FastAPI doesn't know the marker of mountaineer-di, so it can only be us that
    resolves it. It does so once for a request, however often it is depended on.

    """
    runs: list[int] = []

    def counted(q: int) -> int:
        runs.append(q)
        return q

    def twice(
        first: int = MountaineerDepends(counted), second: int = Depends(counted)
    ) -> list[int]:
        return [first, second]

    def both(
        values: list[int] = MountaineerDepends(twice), own: int = Depends(counted)
    ):
        return [*values, own]

    client = TestClient(make_app(view_root, both).app)
    response = client.post("/internal/api/items_controller/call", params={"q": 4})
    assert response.status_code == 200, response.text
    assert response.json()["passthrough"]["value"] == [4, 4, 4]
    assert runs == [4]

    page = client.get("/items", params={"q": 6})
    assert page.status_code == 200, page.text
    assert runs == [4, 6]


def test_dependency_overrides(view_root: Path):
    def current_user(x_token: str = Header()) -> str:
        return f"user of {x_token}"

    def greeting(user: str = Depends(current_user)) -> str:
        return f"hello {user}"

    app = make_app(view_root, greeting)
    client = TestClient(app.app)
    url = "/internal/api/items_controller/call"
    assert client.post(url).status_code == 422

    # The header that the original requires isn't asked of the replacement...
    app.app.dependency_overrides[current_user] = lambda: "tester"
    response = client.post(url)
    assert response.status_code == 200, response.text
    assert response.json()["passthrough"]["value"] == "hello tester"
    assert client.get("/items").status_code == 200

    # ...which gets the parameters that it declares itself
    def impersonated(as_user: int) -> str:
        return f"user {as_user}"

    app.app.dependency_overrides[current_user] = impersonated
    assert client.post(url).status_code == 422
    response = client.post(url, params={"as_user": 7})
    assert response.json()["passthrough"]["value"] == "hello user 7"

    # Replacing the mapping is as good as changing it
    app.app.dependency_overrides = {}
    assert client.post(url).status_code == 422
    assert client.post(url, headers={"x-token": "t"}).status_code == 200


def test_dependency_reaches_the_response(view_root: Path):
    ran: list[str] = []

    def remember(response: Response, background_tasks: BackgroundTasks) -> str:
        response.set_cookie("seen", "yes")
        response.headers["X-Seen"] = "yes"
        background_tasks.add_task(ran.append, "task")
        return "remembered"

    client = TestClient(make_app(view_root, remember).app)
    response = client.post("/internal/api/items_controller/call")
    assert response.status_code == 200, response.text
    assert response.headers["x-seen"] == "yes"
    assert response.cookies["seen"] == "yes"
    assert ran == ["task"]


def test_dependencies_run_like_in_fastapi(view_root: Path):
    events: list[str] = []
    event_loop_thread = threading.get_ident()

    class Shared:
        def __enter__(self):
            events.append("entered")
            return self

        def __exit__(self, *exc: Any):
            events.append("exited")

    shared = Shared()

    def get_shared() -> Shared:
        events.append(
            "blocking" if threading.get_ident() != event_loop_thread else "inline"
        )
        return shared

    async def on_loop() -> str:
        return "loop" if threading.get_ident() != event_loop_thread else "inline"

    def session(client: Shared = Depends(get_shared)):
        events.append("opened")
        try:
            yield "session"
        except HTTPException:
            events.append("failed")
            raise
        finally:
            events.append("closed")

    def value(name: str = Depends(session), where: str = Depends(on_loop)) -> str:
        return name

    app = make_app(view_root, value)

    class FailingController(ControllerBase):
        url = "/failing"
        view_path = "/page.tsx"

        def render(self) -> None:
            return None

        @passthrough
        def fail(self, name: str = Depends(session)) -> None:
            raise HTTPException(status_code=409, detail=name)

    app.register(FailingController())
    client = TestClient(app.app)

    response = client.post("/internal/api/items_controller/call")
    assert response.status_code == 200, response.text
    # A function that may block doesn't run on the event loop, and a context
    # manager that a dependency returns is the dependency's own business
    assert events == ["blocking", "opened", "closed"]

    events.clear()
    response = client.post("/internal/api/failing_controller/fail")
    assert response.status_code == 409
    assert events == ["blocking", "opened", "failed", "closed"]

    events.clear()
    response = client.post("/internal/api/items_controller/stream")
    assert response.status_code == 200, response.text
    assert events == ["blocking", "opened", "closed"]
