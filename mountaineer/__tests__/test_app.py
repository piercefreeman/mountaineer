from contextlib import asynccontextmanager
from html.parser import HTMLParser
from inspect import signature
from json import dumps as json_dumps, loads as json_loads
from pathlib import Path
from re import search as re_search
from unittest.mock import patch

import pytest
from fastapi import APIRouter, FastAPI, Request, status
from fastapi.exceptions import RequestValidationError as RequestValidationErrorRaw
from fastapi.responses import RedirectResponse
from fastapi.testclient import TestClient
from pydantic import BaseModel, ValidationError

from mountaineer.actions.sideeffect_dec import sideeffect
from mountaineer.app import AppController
from mountaineer.config import ConfigBase
from mountaineer.controller import ControllerBase
from mountaineer.controller_layout import LayoutControllerBase
from mountaineer.exceptions import (
    APIException,
    RequestValidationError,
    RequestValidationFailure,
)
from mountaineer.frontend import FrontendEntry
from mountaineer.paths import ManagedViewPath
from mountaineer.plugin import MountaineerPlugin
from mountaineer.render import Metadata, RenderBase
from mountaineer.ssr import render_ssr_async


@pytest.mark.asyncio
@pytest.mark.parametrize("inline_client", [True, False])
@pytest.mark.parametrize(
    "payload",
    [
        "</script><script>globalThis.__injected = true</script>",
        "</ScRiPt><script>globalThis.__injected = true</script>",
        "</script ><script>globalThis.__injected = true</script>",
        "Quotes: \"'`\\; markup: <>&; unicode: café \u2028\u2029",
    ],
    ids=["closing-tag", "mixed-case-tag", "whitespace-tag", "round-trip"],
)
async def test_compile_html_keeps_render_data_inert(
    tmp_path: Path, payload: str, inline_client: bool
):
    class PayloadRender(RenderBase):
        value: str
        nested: dict[str, list[str]]

    class InlineScripts(HTMLParser):
        def __init__(self):
            super().__init__()
            self.scripts: list[str] = []
            self.in_script = False

        def handle_starttag(self, tag, attrs):
            attributes = dict(attrs)
            if (
                tag == "script"
                and attributes.get("type") != "module"
                and "src" not in attributes
            ):
                self.in_script = True
                self.scripts.append("")

        def handle_data(self, data):
            if self.in_script:
                self.scripts[-1] += data

        def handle_endtag(self, tag):
            if tag == "script":
                self.in_script = False

    render = PayloadRender(value=payload, nested={payload: [payload]})
    all_render: dict[str, RenderBase] = {
        "PageController": render,
        "LayoutController": render,
    }
    response = await AppController(view_root=tmp_path).compile_html_async(
        "var SSR = {render: () => ''};",
        render,
        all_render,
        inline_client_script="void 0;" if inline_client else None,
        external_client_imports=None if inline_client else ["/static/page.js"],
    )
    parser = InlineScripts()
    parser.feed(bytes(response.body).decode())
    parser.close()

    # Parse HTML before executing scripts: a browser recognizes closing tags even
    # inside JS strings, and continues to later scripts after a syntax error.
    result = json_loads(
        await render_ssr_async(
            f"""
            var errors = [];
            for (const script of {json_dumps(parser.scripts)}) {{
                try {{ (0, eval)(script); }}
                catch (error) {{ errors.push(error.message); }}
            }}
            var SSR = {{render: () => JSON.stringify({{
                injected: globalThis.__injected === true,
                data: SERVER_DATA,
                errors
            }})}};
            """,
            {},
        )
    )
    assert result == {
        "injected": False,
        "data": {
            key: value.model_dump(mode="json") for key, value in all_render.items()
        },
        "errors": [],
    }


def test_compile_html_sync_is_deprecated_but_still_renders(tmp_path: Path):
    class PageRender(RenderBase):
        name: str

    render = PageRender(name="sync")
    with pytest.warns(DeprecationWarning, match="compile_html_async"):
        response = AppController(view_root=tmp_path).compile_html(
            "var SSR = {render: () => `<p>${SERVER_DATA.PageController.name}</p>`};",
            render,
            {"PageController": render},
            inline_client_script="void 0;",
        )
    assert "<p>sync</p>" in bytes(response.body).decode()


def test_requires_render_return_value():
    """
    The AppController is in charge of validating our render return value. Since renders are not
    decorated, the best place to validate is during a mount.

    """

    class TestControllerWithoutRenderMarkup(ControllerBase):
        url = "/"
        view_path = "/page.tsx"

        def render(self):
            return None

    class TestControllerWithRenderMarkup(ControllerBase):
        url = "/"
        view_path = "/page.tsx"

        def render(self) -> None:
            return None

    app = AppController(view_root=Path(""))
    with pytest.raises(ValueError, match="must have a return type annotation"):
        app.register(TestControllerWithoutRenderMarkup())

    app.register(TestControllerWithRenderMarkup())


def test_validates_layouts_exclude_urls():
    """
    The app controller should reject the registration of layouts that specify
    a url.

    """

    class TestLayoutController(LayoutControllerBase):
        # Not allowed, but might typehint correctly because the ControllerBase
        # superclass supports it.
        url = "/layout_url"
        view_path = "/test.tsx"

        async def render(self) -> None:
            pass

    app_controller = AppController(view_root=Path(""))
    with pytest.raises(ValueError, match="are not directly mountable to the router"):
        app_controller.register(TestLayoutController())


def test_format_exception_model():
    class ExampleException(APIException):
        status_code = 401
        value: str

    app = AppController(view_root=Path(""))
    formatted_exception = app._format_exception_model(ExampleException)

    assert formatted_exception.status_code == 401
    assert formatted_exception.schema_name == "ExampleException"
    assert (
        formatted_exception.schema_name_long
        == "mountaineer.__tests__.test_app.ExampleException"
    )
    assert set(formatted_exception.schema_value["required"]) == {
        "value",
        # Inherited from the superclass
        "status_code",
        "detail",
        "headers",
    }


def test_view_root_from_config(tmp_path: Path):
    class MockConfig(ConfigBase):
        PACKAGE: str | None = "test_webapp"

    # Simulate a package with a views directory
    (tmp_path / "views").mkdir()

    with patch("mountaineer.app.resolve_package_path") as mock_resolve_package_path:
        mock_resolve_package_path.return_value = tmp_path

        app = AppController(config=MockConfig())
        assert app._view_root == tmp_path / "views"

        assert mock_resolve_package_path.call_count == 1
        assert mock_resolve_package_path.call_args[0] == ("test_webapp",)


def test_passthrough_fastapi_args():
    did_run_lifespan = False

    @asynccontextmanager
    async def app_lifespan(app: FastAPI):
        nonlocal did_run_lifespan
        did_run_lifespan = True
        yield

    app = AppController(view_root=Path(""), fastapi_args=dict(lifespan=app_lifespan))

    with TestClient(app.app):
        assert did_run_lifespan


@pytest.mark.parametrize(
    "environment, enabled, expected_status",
    [
        ("development", None, 200),
        ("production", None, 404),
        ("production", "true", 200),
        ("development", "false", 404),
    ],
)
def test_openapi_routes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    environment: str,
    enabled: str | None,
    expected_status: int,
):
    if enabled is None:
        monkeypatch.delenv("OPENAPI_ENABLED", raising=False)
    else:
        monkeypatch.setenv("OPENAPI_ENABLED", enabled)
    controller = AppController(
        view_root=tmp_path, config=ConfigBase(ENVIRONMENT=environment)
    )

    class PageRender(RenderBase):
        value: int

    class PageController(ControllerBase):
        url = "/"
        view_path = "page.tsx"

        def render(self) -> PageRender:
            return PageRender(value=1, metadata=Metadata(title="Page"))

        @sideeffect
        def refresh(self) -> None:
            pass

    controller.register(PageController())
    action = "/internal/api/page_controller/refresh"

    with TestClient(controller.app) as client:
        for path in ("/openapi.json", "/docs", "/docs/oauth2-redirect", "/redoc"):
            assert client.get(path).status_code == expected_status, path
        response = client.post(action, headers={"referer": "http://testserver/"})
        assert response.json()["sideeffect"] == {"value": 1}

    assert "post" in controller.app.openapi()["paths"][action]


def test_explicit_openapi_urls_in_production(tmp_path: Path):
    controller = AppController(
        view_root=tmp_path,
        config=ConfigBase(ENVIRONMENT="production"),
        fastapi_args={
            "openapi_url": "/schema.json",
            "docs_url": "/api-docs",
            "redoc_url": None,
        },
    )

    with TestClient(controller.app) as client:
        assert client.get("/schema.json").json() == controller.app.openapi()
        assert client.get("/api-docs").status_code == 200
        for path in ("/openapi.json", "/docs", "/redoc"):
            assert client.get(path).status_code == 404, path


def test_unique_controller_names():
    def make_controller(unique_url: str):
        class ExampleController(ControllerBase):
            url = unique_url
            view_path = unique_url

            def render(self) -> None:
                pass

        return ExampleController

    app = AppController(view_root=Path(""))
    app.register(make_controller("/example")())

    with pytest.raises(ValueError, match="already registered"):
        app.register(make_controller("/example2")())


def test_plugin_to_webserver_includes_plugin_router(tmp_path: Path):
    view_root = tmp_path / "plugin_views"
    view_root.mkdir()

    class PluginController(ControllerBase):
        url = "/plugin"
        view_path = "/plugin/page.tsx"

        def render(self) -> None:
            return None

    router = APIRouter()

    @router.get("/plugin-health")
    def plugin_health():
        return {"status": "ok"}

    plugin = MountaineerPlugin(
        name="plugin-test",
        controllers=[PluginController],
        view_root=view_root,
        router=router,
    )

    with TestClient(plugin.to_webserver().app) as client:
        response = client.get("/plugin-health")
        assert response.status_code == 200
        assert response.json() == {"status": "ok"}


def test_register_plugin_includes_plugin_router(tmp_path: Path):
    host_view_root = tmp_path / "host_views"
    host_view_root.mkdir()

    plugin_view_root = tmp_path / "plugin_views"
    plugin_view_root.mkdir()
    (plugin_view_root / ".mountaineer" / "static").mkdir(parents=True)
    (plugin_view_root / ".mountaineer" / "ssr").mkdir()
    (plugin_view_root / ".mountaineer" / "static" / "plugin_controller.js").write_text(
        "console.log('plugin');"
    )
    (plugin_view_root / ".mountaineer" / "ssr" / "plugin_controller.js").write_text(
        "export default null;"
    )

    class PluginController(ControllerBase):
        url = "/plugin"
        view_path = "/plugin/page.tsx"

        def render(self) -> None:
            return None

    router = APIRouter()

    @router.get("/plugin-api")
    def plugin_api():
        return {"plugin": "ok"}

    plugin = MountaineerPlugin(
        name="plugin-test",
        controllers=[PluginController],
        view_root=plugin_view_root,
        router=router,
    )

    app = AppController(view_root=host_view_root)
    app.register(plugin)

    assert plugin.get_controllers()[0]._scripts_prefix == "/static_plugins/plugin-test"

    with TestClient(app.app) as client:
        response = client.get("/plugin-api")
        assert response.status_code == 200
        assert response.json() == {"plugin": "ok"}


def test_register_router_only_plugin_without_view_root(tmp_path: Path):
    host_view_root = tmp_path / "host_views"
    host_view_root.mkdir()

    router = APIRouter()

    @router.get("/plugin-api")
    def plugin_api():
        return {"plugin": "ok"}

    plugin = MountaineerPlugin(
        name="plugin-test",
        router=router,
    )

    app = AppController(view_root=host_view_root)
    app.register(plugin)

    with TestClient(app.app) as client:
        response = client.get("/plugin-api")
        assert response.status_code == 200
        assert response.json() == {"plugin": "ok"}


def test_register_plugin_infers_view_root_from_controller_paths(tmp_path: Path):
    host_view_root = tmp_path / "host_views"
    host_view_root.mkdir()

    plugin_view_root = tmp_path / "plugin_views"
    plugin_view_root.mkdir()
    (plugin_view_root / ".mountaineer" / "static").mkdir(parents=True)
    (plugin_view_root / ".mountaineer" / "ssr").mkdir()
    (plugin_view_root / ".mountaineer" / "static" / "plugin_controller.js").write_text(
        "console.log('plugin');"
    )
    (plugin_view_root / ".mountaineer" / "ssr" / "plugin_controller.js").write_text(
        "export default null;"
    )

    class PluginController(ControllerBase):
        url = "/plugin"
        view_path = ManagedViewPath.from_view_root(plugin_view_root) / "plugin/page.tsx"

        def render(self) -> None:
            return None

    plugin = MountaineerPlugin(
        name="plugin-test",
        controllers=[PluginController],
    )

    app = AppController(view_root=host_view_root)
    app.register(plugin)

    with TestClient(app.app) as client:
        response = client.get("/static_plugins/plugin-test/plugin_controller.js")
        assert response.status_code == 200
        assert "console.log('plugin');" in response.text


def test_get_value_mask_for_signature():
    def target_fn(a: int, b: str):
        pass

    values = {
        "a": 1,
        "b": "test",
        "c": "other",
    }

    app = AppController(view_root=Path(""))
    assert app._get_value_mask_for_signature(
        signature(target_fn),
        values,
    ) == {
        "a": 1,
        "b": "test",
    }


class RedirectRender(RenderBase):
    pass


class RedirectController(ControllerBase):
    url = "/redirect"
    view_path = "/test.tsx"

    async def render(self) -> RedirectRender:
        return RedirectRender(
            metadata=Metadata(
                explicit_response=RedirectResponse(
                    status_code=status.HTTP_307_TEMPORARY_REDIRECT, url="/"
                )
            )
        )


def test_explicit_response_metadata():
    app = AppController(view_root=Path(""))
    app.register(RedirectController())

    with TestClient(app.app) as client:
        response = client.get("/redirect", follow_redirects=False)
        assert response.status_code == status.HTTP_307_TEMPORARY_REDIRECT
        assert response.headers["location"] == "/"


@pytest.mark.asyncio
async def test_parse_validation_exception():
    """
    Test that FastAPI validation errors are correctly parsed into our RequestValidationError format.
    """

    class TestModel(BaseModel):
        age: int

    app_controller = AppController(view_root=Path(""))

    # Create a test request with invalid data
    request = Request(
        scope={
            "type": "http",
            "method": "POST",
            "path": "/",
            "headers": [],
        }
    )

    # Create a validation error by trying to validate invalid data
    raw_error: RequestValidationErrorRaw | None = None
    try:
        TestModel.model_validate({"age": "not_a_number"})
    except ValidationError as e:
        raw_error = RequestValidationErrorRaw(errors=e.errors())

    # Test the parsing
    assert raw_error
    with pytest.raises(RequestValidationError) as exc_info:
        await app_controller._parse_validation_exception(request, raw_error)

    exception = exc_info.value
    assert len(exception.internal_model.errors) == 1  # type: ignore
    error = exception.internal_model.errors[0]  # type: ignore
    assert isinstance(error, RequestValidationFailure)

    # Verify the error is parsed correctly
    assert error.error_type == "int_parsing"
    assert error.location == ["age"]
    assert "input should be a valid integer" in error.message.lower()
    assert error.value_input == "not_a_number"


def test_invalidate_view_clears_frontend_entry(tmp_path: Path):
    """
    Test that invalidate_view properly clears caches when files change in development.
    This is the core logic that should trigger when JS/TS files change.
    """

    # Create a minimal view structure
    view_dir = tmp_path / "views"
    view_dir.mkdir()

    # Create a test page file
    test_page = view_dir / "test" / "page.tsx"
    test_page.parent.mkdir(parents=True)
    test_page.write_text("export default function Page() { return <div>Test</div>; }")

    # Create node_modules for cache config
    node_modules = view_dir / "node_modules"
    node_modules.mkdir()

    # Create app and controller
    app = AppController(view_root=view_dir)

    class TestController(ControllerBase):
        url = "/test"
        view_path = "test/page.tsx"

        def render(self) -> None:
            return None

    controller = TestController()
    app.register(controller)

    # Get the controller definition
    controller_definitions = app.graph.get_definitions_for_cls(TestController)
    assert len(controller_definitions) == 1
    controller_definition = controller_definitions[0]

    controller_definition.frontend = FrontendEntry(
        server_script="server", client_script="client"
    )
    app.invalidate_view(test_page)
    assert controller_definition.frontend is None


def test_invalidate_view_clears_all_frontend_entries(tmp_path: Path):
    """
    Test that invalidate_view clears ALL development caches when any view file changes.
    This is the new aggressive behavior since we don't parse import dependencies.
    """

    # Create view structure
    view_dir = tmp_path / "views"
    view_dir.mkdir()
    node_modules = view_dir / "node_modules"
    node_modules.mkdir()

    # Create multiple files
    test_page1 = view_dir / "test1" / "page.tsx"
    test_page1.parent.mkdir(parents=True)
    test_page1.write_text(
        "export default function Page1() { return <div>Test1</div>; }"
    )

    test_page2 = view_dir / "test2" / "page.tsx"
    test_page2.parent.mkdir(parents=True)
    test_page2.write_text(
        "export default function Page2() { return <div>Test2</div>; }"
    )

    # Create an unrelated component that could be imported by any page
    component_file = view_dir / "components" / "shared.tsx"
    component_file.parent.mkdir(parents=True)
    component_file.write_text("export const SharedComponent = () => <div>Shared</div>;")

    # Create app and controllers
    app = AppController(view_root=view_dir)

    class TestController1(ControllerBase):
        url = "/test1"
        view_path = "test1/page.tsx"

        def render(self) -> None:
            return None

    class TestController2(ControllerBase):
        url = "/test2"
        view_path = "test2/page.tsx"

        def render(self) -> None:
            return None

    controller1 = TestController1()
    controller2 = TestController2()

    app.register(controller1)
    app.register(controller2)

    # Get the definitions
    controller1_def = app.graph.get_definitions_for_cls(TestController1)[0]
    controller2_def = app.graph.get_definitions_for_cls(TestController2)[0]

    controller1_def.frontend = FrontendEntry(
        server_script="server-1", client_script="client-1"
    )
    controller2_def.frontend = FrontendEntry(
        server_script="server-2", client_script="client-2"
    )
    app.invalidate_view(component_file)
    assert controller1_def.frontend is None
    assert controller2_def.frontend is None


def test_invalidate_view_ignores_files_outside_view_root(tmp_path: Path):
    """
    Test that invalidate_view ignores files outside the view root directory.
    """

    # Create view structure
    view_dir = tmp_path / "views"
    view_dir.mkdir()
    node_modules = view_dir / "node_modules"
    node_modules.mkdir()

    # Create test page
    test_page = view_dir / "test" / "page.tsx"
    test_page.parent.mkdir(parents=True)
    test_page.write_text("export default function Page() { return <div>Test</div>; }")

    # Create file outside view root
    outside_file = tmp_path / "outside" / "file.tsx"
    outside_file.parent.mkdir(parents=True)
    outside_file.write_text(
        "export default function Outside() { return <div>Outside</div>; }"
    )

    # Create app and controller
    app = AppController(view_root=view_dir)

    class TestController(ControllerBase):
        url = "/test"
        view_path = "test/page.tsx"

        def render(self) -> None:
            return None

    controller = TestController()
    app.register(controller)

    controller_definition = app.graph.get_definitions_for_cls(TestController)[0]

    controller_definition.frontend = FrontendEntry(
        server_script="server", client_script="client"
    )
    app.invalidate_view(outside_file)
    assert controller_definition.frontend is not None


def test_page_route_answers_client_navigation_with_json(tmp_path: Path):
    view_root = tmp_path / "views"
    (view_root / "app" / "detail").mkdir(parents=True)
    (view_root / "app" / "layout.tsx").write_text("export default () => null;")
    (view_root / "app" / "detail" / "page.tsx").write_text("export default () => null;")

    class ShellRender(RenderBase):
        section: str

    class DetailRender(RenderBase):
        item_id: str

    class ShellLayout(LayoutControllerBase):
        view_path = "/app/layout.tsx"

        def render(self) -> ShellRender:
            return ShellRender(section="items")

    class DetailPage(ControllerBase):
        url = "/detail/{item_id}"
        view_path = "/app/detail/page.tsx"

        # render() may take the request itself; the navigation check must not
        # compete with it for FastAPI's single Request parameter.
        def render(self, item_id: str, request: Request) -> DetailRender:
            assert request.url.path == f"/detail/{item_id}"
            return DetailRender(
                item_id=item_id,
                metadata=Metadata(title=f"Item {item_id}"),
            )

    app = AppController(view_root=view_root)
    app.register(ShellLayout())
    app.register(DetailPage())
    for definition in app.graph.controllers:
        definition.frontend = FrontendEntry(
            # Server rendering sees the same location the client hooks read.
            server_script=(
                "var SSR = {x: () => '<main>' + "
                "SERVER_DATA['$location'].params.item_id + "
                "SERVER_DATA['$location'].search + '</main>'};"
            ),
            client_imports=("/static/detail_page.js?v=1",),
            # CSS that the page's components import.
            stylesheets=("/static/detail_page-abc.css?v=1",),
        )

    with TestClient(app.app) as client:
        navigation = client.get(
            "/detail/42?tab=notes", headers={"X-Mountaineer-Navigate": "1"}
        )
        document = client.get("/detail/42?tab=notes")

    assert navigation.status_code == 200
    assert navigation.headers["X-Mountaineer-Navigate"] == "1"
    assert navigation.headers["Vary"] == "X-Mountaineer-Navigate"
    payload = navigation.json()
    # Render data for the whole hierarchy, outermost layout first, so layouts
    # that stay mounted can pick up their new values, then the page location.
    assert list(payload["server_data"]) == ["ShellLayout", "DetailPage", "$location"]
    assert payload["server_data"]["ShellLayout"]["section"] == "items"
    assert payload["server_data"]["DetailPage"]["item_id"] == "42"
    assert payload["server_data"]["$location"] == {
        "pathname": "/detail/42",
        "search": "?tab=notes",
        "route": "/detail/{item_id}",
        "params": {"item_id": "42"},
    }
    assert payload["client_imports"] == ["/static/detail_page.js?v=1"]
    assert "<title>Item 42</title>" in payload["head"]
    stylesheet = '<link rel="stylesheet" href="/static/detail_page-abc.css?v=1" />'
    assert stylesheet in payload["head"]

    # A plain request still gets the full document, and declares that the same
    # URL varies on the navigation header.
    assert document.headers["content-type"].startswith("text/html")
    assert document.headers["Vary"] == "X-Mountaineer-Navigate"
    assert document.headers.get("X-Mountaineer-Navigate") is None
    assert "<main>42?tab=notes</main>" in document.text
    # Between the head markers, so the router swaps it along with the page.
    head = document.text.split('content="start" />')[1].split(
        '<meta name="mountaineer-head" content="end"'
    )[0]
    assert stylesheet in head

    # The document tells the router which URLs are pages it can open in place;
    # layouts have no URL of their own.
    routes = re_search(r"var MOUNTAINEER_ROUTES = (.*?);", document.text)
    assert routes is not None
    assert json_loads(routes.group(1)) == ["/detail/{item_id}"]


def test_client_navigation_passes_explicit_responses_through():
    app = AppController(view_root=Path(""))
    app.register(RedirectController())

    with TestClient(app.app) as client:
        response = client.get(
            "/redirect",
            headers={"X-Mountaineer-Navigate": "1"},
            follow_redirects=False,
        )

    assert response.status_code == status.HTTP_307_TEMPORARY_REDIRECT
    assert response.headers["location"] == "/"
