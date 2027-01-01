from pathlib import Path
from typing import Literal
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from mountaineer.app import AppController
from mountaineer.controller import ControllerBase
from mountaineer.frontend import (
    BuildMetadata,
    resolve_frontend,
    vite_stylesheets,
    write_build_metadata,
)
from mountaineer.paths import ManagedViewPath
from mountaineer.render import LinkAttribute, Metadata, RenderNull
from mountaineer.runtime import RuntimePayload, ServerConfig, set_runtime_payload


class RuntimeController(ControllerBase):
    url = "/"
    view_path = "home/page.tsx"

    def render(self) -> None:
        return None


def runtime_payload(
    mode: Literal["development", "production"],
    *,
    dev_server_origin: str | None = None,
) -> RuntimePayload:
    return RuntimePayload(
        schema_version=1,
        mode=mode,
        generation=1,
        webcontroller="package.app:controller",
        server=ServerConfig(host="127.0.0.1", port=5006),
        dev_server_origin=dev_server_origin,
    )


def test_production_runtime_disables_openapi_without_config(tmp_path: Path):
    set_runtime_payload(runtime_payload("production"))
    try:
        app = AppController(view_root=tmp_path)
    finally:
        set_runtime_payload(None)

    with TestClient(app.app) as client:
        assert client.get("/openapi.json").status_code == 404
        assert client.get("/docs").status_code == 404
        assert client.get("/redoc").status_code == 404


def test_production_frontend_is_resolved_from_route_definition(tmp_path: Path):
    view_root = tmp_path / "views"
    page = view_root / "home" / "page.tsx"
    page.parent.mkdir(parents=True)
    page.write_text("export default function Home() {}")
    (view_root / ".mountaineer" / "ssr").mkdir(parents=True)
    (view_root / ".mountaineer" / "static").mkdir()
    (view_root / ".mountaineer" / "ssr" / "runtime_controller.js").write_text(
        "server bundle"
    )
    (view_root / ".mountaineer" / "static" / "runtime_controller.js").write_text(
        "client bundle"
    )

    set_runtime_payload(runtime_payload("production"))
    try:
        app = AppController(view_root=view_root)
        app.register(RuntimeController())
        definition = app.graph.get_definitions_for_cls(RuntimeController)[0]
        frontend = resolve_frontend(
            definition,
            build_metadata=BuildMetadata(
                static_artifact_shas={"runtime_controller.js": "coordinated"}
            ),
        )
    finally:
        set_runtime_payload(None)

    assert frontend.server_script == "server bundle"
    assert frontend.client_imports == ("/static/runtime_controller.js?v=coordinated",)
    assert not hasattr(definition.controller, "_ssr_path")
    assert not hasattr(definition.controller, "_bundled_scripts")


@pytest.mark.asyncio
async def test_vite_client_is_generated_without_route_files(tmp_path: Path):
    view_root = tmp_path / "views"
    page = view_root / "home" / "page.tsx"
    page.parent.mkdir(parents=True)
    page.write_text("export default function Home() { return <div /> }")
    styles = view_root / "main.css"
    styles.write_text("body { color: hotpink; }")

    payload = runtime_payload("development", dev_server_origin="http://127.0.0.1:5173")
    set_runtime_payload(payload)
    try:
        app = AppController(view_root=view_root)
        app.register(RuntimeController())
        definition = app.graph.get_definitions_for_cls(RuntimeController)[0]
        with patch(
            "mountaineer.frontend.mountaineer_rs.compile_frontend_ssr",
            return_value=("server bundle", "source map"),
        ):
            frontend = resolve_frontend(
                definition,
                build_metadata=None,
            )
        with patch(
            "mountaineer.app.render_ssr_async",
            AsyncMock(return_value="<main>Home</main>"),
        ):
            response = await app.compile_html_async(
                frontend.server_script,
                RenderNull(),
                {"RuntimeController": RenderNull()},
                inline_client_script=None,
                external_client_imports=list(frontend.client_imports),
            )
        stylesheets = vite_stylesheets(view_root)
    finally:
        set_runtime_payload(None)

    assert frontend.client_imports[0].startswith(
        "http://127.0.0.1:5173/@mountaineer/client?"
    )
    assert ".mountaineer-vite" not in frontend.client_imports[0]
    assert stylesheets == [
        (
            f"http://127.0.0.1:5173/@fs/{styles.resolve().as_posix()}?direct",
            styles.resolve().as_posix(),
        )
    ]
    html = bytes(response.body).decode()
    assert html.index('rel="stylesheet"') < html.index("</head>") < html.index("<body>")
    assert f"@fs/{styles.resolve().as_posix()}?direct" in html
    assert not (view_root / ".mountaineer-vite").exists()


def test_build_metadata_hashes_final_static_assets(tmp_path: Path):
    view_root = ManagedViewPath.from_view_root(tmp_path / "views")
    view_root.mkdir()
    static_dir = view_root.get_managed_static_dir()
    (static_dir / "app_main.css").write_text("body {}")
    (static_dir / "home.js").write_text("export default null")

    write_build_metadata(view_root)

    metadata = BuildMetadata.model_validate_json(
        (view_root.get_managed_metadata_dir() / "metadata.json").read_text()
    )
    assert set(metadata.static_artifact_shas) == {"app_main.css", "home.js"}


def build_stylesheets(view_root: ManagedViewPath, sources: list[str]) -> None:
    """
    Lay out source stylesheets and their compiled copies the way `mountaineer
    build` does, then record the build metadata.
    """
    static_dir = view_root.get_managed_static_dir()
    for source in sources:
        path = view_root / source
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("body {}")
        compiled = source.removesuffix(".css").replace("/", "_") + ".css"
        (static_dir / compiled).write_text(f"/* {source} */")
    write_build_metadata(view_root)


def test_build_metadata_records_compiled_stylesheets(tmp_path: Path):
    view_root = ManagedViewPath.from_view_root(tmp_path / "views")
    view_root.mkdir()
    build_stylesheets(view_root, ["app/main.css", "admin/theme.css"])
    # Dependencies are never compiled, so they are not linked
    (view_root / "node_modules" / "pkg").mkdir(parents=True)
    (view_root / "node_modules" / "pkg" / "index.css").write_text("body {}")
    write_build_metadata(view_root)

    metadata = BuildMetadata.model_validate_json(
        (view_root.get_managed_metadata_dir() / "metadata.json").read_text()
    )
    assert metadata.stylesheets == ["admin_theme.css", "app_main.css"]


def test_build_metadata_from_older_builds_has_no_stylesheets():
    metadata = BuildMetadata.model_validate_json('{"static_artifact_shas": {}}')
    assert metadata.stylesheets == []


@pytest.mark.asyncio
async def test_production_pages_link_compiled_stylesheets(tmp_path: Path):
    view_root = ManagedViewPath.from_view_root(tmp_path / "views")
    page = view_root / "home" / "page.tsx"
    page.parent.mkdir(parents=True)
    page.write_text("export default function Home() {}")
    build_stylesheets(view_root, ["app/main.css", "admin/theme.css"])

    set_runtime_payload(runtime_payload("production"))
    try:
        app = AppController(
            view_root=view_root,
            global_metadata=Metadata(
                links=[
                    LinkAttribute(rel="preconnect", href="https://fonts.example.com"),
                    # Listed by hand, as apps had to before; still linked only once
                    LinkAttribute(rel="stylesheet", href="/static/app_main.css"),
                ]
            ),
        )
        with patch(
            "mountaineer.app.render_ssr_async",
            AsyncMock(return_value="<main>Home</main>"),
        ):
            response = await app.compile_html_async(
                "server bundle",
                RenderNull(),
                {"RuntimeController": RenderNull()},
                external_client_imports=["/static/runtime_controller.js"],
            )
    finally:
        set_runtime_payload(None)

    html = bytes(response.body).decode()
    head = html[: html.index("</head>")]
    shas = app.get_build_metadata().static_artifact_shas
    admin = f'href="/static/admin_theme.css?sha={shas["admin_theme.css"]}"'
    main = f'href="/static/app_main.css?sha={shas["app_main.css"]}"'
    assert head.count(admin) == 1
    assert head.count(main) == 1
    assert head.index("fonts.example.com") < head.index(admin) < head.index(main)


@pytest.mark.asyncio
async def test_production_pages_without_global_metadata_link_stylesheets(
    tmp_path: Path,
):
    view_root = ManagedViewPath.from_view_root(tmp_path / "views")
    page = view_root / "home" / "page.tsx"
    page.parent.mkdir(parents=True)
    page.write_text("export default function Home() {}")
    build_stylesheets(view_root, ["app/main.css"])

    set_runtime_payload(runtime_payload("production"))
    try:
        app = AppController(view_root=view_root)
        with patch(
            "mountaineer.app.render_ssr_async",
            AsyncMock(return_value="<main>Home</main>"),
        ):
            response = await app.compile_html_async(
                "server bundle",
                RenderNull(),
                {"RuntimeController": RenderNull()},
                external_client_imports=["/static/runtime_controller.js"],
            )
    finally:
        set_runtime_payload(None)

    html = bytes(response.body).decode()
    assert '<link rel="stylesheet" href="/static/app_main.css?sha=' in html
