"""
Actions run with the signed-in user's cookies, so a browser acting for another
site must not be able to call them.

"""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from mountaineer.actions.passthrough_dec import passthrough
from mountaineer.actions.sideeffect_dec import sideeffect
from mountaineer.app import AppController
from mountaineer.config import ConfigBase, unregister_config
from mountaineer.controller import ControllerBase
from mountaineer.frontend import FrontendEntry
from mountaineer.render import RenderBase

DELETE_URL = "/internal/api/items_controller/delete_item?item_id=3"
RENAME_URL = "/internal/api/items_controller/rename_item"


class ItemsRender(RenderBase):
    items: list[int]


class ItemsController(ControllerBase):
    url = "/items"
    view_path = "/items/page.tsx"

    def __init__(self):
        super().__init__()
        self.items = [1, 2, 3]
        self.names: dict[int, str] = {}

    def render(self) -> ItemsRender:
        return ItemsRender(items=self.items)

    # Every parameter fits in the query string, so a plain HTML form on any
    # site can produce this request.
    @sideeffect
    def delete_item(self, item_id: int) -> None:
        self.items.remove(item_id)

    @passthrough
    def rename_item(self, item_id: int, name: str) -> None:
        self.names[item_id] = name


@pytest.fixture
def view_root(tmp_path: Path) -> Path:
    (tmp_path / "items").mkdir()
    (tmp_path / "items" / "page.tsx").write_text("")
    return tmp_path


@pytest.fixture
def controller(view_root: Path) -> ItemsController:
    return ItemsController()


@pytest.fixture
def client(view_root: Path, controller: ItemsController):
    app = AppController(view_root=view_root)
    app.register(controller)
    with TestClient(app.app, base_url="https://app.example") as client:
        yield client


@pytest.mark.parametrize(
    "headers",
    [
        # What a current browser sends with a form another site submitted.
        {"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"},
        # A sibling subdomain, which may be user content or a takeover.
        {"Origin": "https://blog.app.example", "Sec-Fetch-Site": "same-site"},
        # A browser from before Sec-Fetch-Site.
        {"Origin": "https://evil.example"},
        # A sandboxed frame or a data: URL.
        {"Origin": "null"},
        # A proxy or extension that drops Origin doesn't open the door.
        {"Sec-Fetch-Site": "cross-site"},
    ],
)
def test_actions_refuse_requests_from_other_sites(
    client: TestClient, controller: ItemsController, headers: dict[str, str]
):
    client.cookies.set("session", "victim")

    response = client.post(DELETE_URL, headers=headers)
    assert response.status_code == 403
    assert controller.items == [1, 2, 3]

    response = client.post(
        RENAME_URL, params={"item_id": 1, "name": "owned"}, headers=headers
    )
    assert response.status_code == 403
    assert controller.names == {}


@pytest.mark.parametrize(
    "headers",
    [
        # fetch() from one of the app's own pages.
        {"Origin": "https://app.example", "Sec-Fetch-Site": "same-origin"},
        {"Origin": "https://app.example"},
        # Behind a proxy that terminates TLS, the page's scheme isn't the one
        # the app is reached over.
        {"Origin": "http://app.example"},
        # Not a browser: scripts, tests, and other servers send neither header.
        {},
    ],
)
def test_actions_accept_the_apps_own_requests(
    client: TestClient, controller: ItemsController, headers: dict[str, str]
):
    response = client.post(DELETE_URL, headers=headers)
    assert response.status_code == 200
    assert controller.items == [1, 2]


def test_pages_are_still_reachable_from_other_sites(
    view_root: Path, controller: ItemsController
):
    app = AppController(view_root=view_root)
    app.register(controller)
    for definition in app.graph.controllers:
        definition.frontend = FrontendEntry(
            server_script="var SSR = {x: () => '<main></main>'};",
            client_imports=("/static/items.js",),
        )

    # Following a link from another site is an ordinary way to arrive.
    with TestClient(app.app, base_url="https://app.example") as client:
        response = client.get("/items", headers={"Sec-Fetch-Site": "cross-site"})
    assert response.status_code == 200


def test_trusted_origins_may_call_actions(view_root: Path, controller: ItemsController):
    unregister_config()
    try:
        app = AppController(
            view_root=view_root,
            config=ConfigBase(ACTION_TRUSTED_ORIGINS=["https://admin.example/"]),
        )
        app.register(controller)
        with TestClient(app.app, base_url="https://app.example") as client:
            trusted = client.post(
                DELETE_URL,
                headers={
                    "Origin": "https://admin.example",
                    "Sec-Fetch-Site": "cross-site",
                },
            )
            other = client.post(
                RENAME_URL,
                params={"item_id": 1, "name": "owned"},
                headers={
                    "Origin": "https://evil.example",
                    "Sec-Fetch-Site": "cross-site",
                },
            )
    finally:
        unregister_config()

    assert trusted.status_code == 200
    assert controller.items == [1, 2]
    assert other.status_code == 403
    assert controller.names == {}
