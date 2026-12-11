from dataclasses import dataclass
from hashlib import md5
from json import loads as json_loads
from pathlib import Path
from typing import TYPE_CHECKING, cast
from urllib.parse import urlencode

from pydantic import BaseModel

from mountaineer import mountaineer as mountaineer_rs  # type: ignore
from mountaineer.paths import ManagedViewPath
from mountaineer.runtime import get_runtime_payload

if TYPE_CHECKING:
    from mountaineer.graph.app_graph import ControllerDefinition, EntryFrame


@dataclass(frozen=True)
class FrontendEntry:
    server_script: str
    client_script: str | None = None
    client_imports: tuple[str, ...] = ()
    server_sourcemap: str | None = None
    stylesheets: tuple[str, ...] = ()
    """
    Stylesheets that the page's components import, linked in its head.
    """


PAGE_STYLES_FILE = "mountaineer-styles.json"


class BuildMetadata(BaseModel):
    static_artifact_shas: dict[str, str]

    # Compiled stylesheets, relative to the static directory, in the order they
    # should be linked into every page. Older builds omit this field.
    stylesheets: list[str] = []


def write_build_metadata(view_root: ManagedViewPath) -> None:
    """
    Persist content hashes for the compiled static assets.

    :param view_root: The managed frontend directory containing the static assets
    """
    static_dir = view_root.get_managed_static_dir()
    static_artifact_shas = {
        path.relative_to(static_dir).as_posix(): md5(path.read_bytes()).hexdigest()
        for path in static_dir.rglob("*")
        if path.is_file()
    }
    metadata = BuildMetadata(
        static_artifact_shas=static_artifact_shas,
        stylesheets=[
            name
            for name in (
                stylesheet_artifact_name(view_root, style)
                for style in vite_style_paths(view_root)
            )
            if name in static_artifact_shas
        ],
    )
    (view_root.get_managed_metadata_dir() / "metadata.json").write_text(
        metadata.model_dump_json()
    )


def resolve_frontend(
    definition: "ControllerDefinition",
    *,
    build_metadata: BuildMetadata | None,
) -> FrontendEntry:
    """
    Resolve and cache the frontend assets for a controller.

    :param definition: The controller and view paths to resolve
    :param build_metadata: Content hashes for production assets, when available
    :return: The scripts and imports needed to render the controller
    :raises ValueError: If a required production artifact is missing
    """
    if definition.frontend is not None:
        return definition.frontend

    if definition.development_enabled:
        definition.frontend = _development_entry(definition)
    else:
        definition.frontend = _production_entry(definition, build_metadata)
    return definition.frontend


def _development_entry(definition: "ControllerDefinition") -> FrontendEntry:
    payload = get_runtime_payload()
    if payload is None or payload.dev_server_origin is None:
        raise RuntimeError("Development frontend requires the Mountaineer Vite server")

    frames = definition.get_entry_frames()
    # Error boundaries only exist in the browser.
    views = [str(frame.path) for frame in frames if not frame.error]
    script, source_map = mountaineer_rs.compile_frontend_ssr(
        str(definition.view_root),
        views,
    )
    return FrontendEntry(
        server_script=cast(str, script),
        server_sourcemap=cast(str | None, source_map),
        client_imports=(
            vite_client_url(
                payload.dev_server_origin,
                frames,
                vite_style_paths(definition.view_root),
            ),
        ),
    )


def _production_entry(
    definition: "ControllerDefinition",
    build_metadata: BuildMetadata | None,
) -> FrontendEntry:
    script_name = definition.controller.script_name
    server_path = (
        definition.view_root.get_managed_ssr_dir(create_dir=False) / f"{script_name}.js"
    )
    client_name = f"{script_name}.js"
    client_path = (
        definition.view_root.get_managed_static_dir(create_dir=False) / client_name
    )
    for path in (server_path, client_path):
        if not path.is_file():
            raise ValueError(
                f"Missing frontend artifact {path}. Run the Mountaineer build command first."
            )

    client_hash = (
        build_metadata.static_artifact_shas.get(client_name)
        if build_metadata is not None
        else None
    )
    if client_hash is None:
        client_hash = md5(client_path.read_bytes()).hexdigest()

    static_dir = client_path.parent
    styles_path = static_dir / PAGE_STYLES_FILE
    page_styles = (
        json_loads(styles_path.read_text()).get(client_name, [])
        if styles_path.is_file()
        else []
    )
    stylesheets = tuple(
        f"{definition.static_url}/{name}?v="
        + (
            (build_metadata.static_artifact_shas.get(name) if build_metadata else None)
            or md5((static_dir / name).read_bytes()).hexdigest()
        )
        for name in page_styles
    )

    source_map_path = server_path.with_suffix(".js.map")
    return FrontendEntry(
        server_script=server_path.read_text(),
        server_sourcemap=(
            source_map_path.read_text() if source_map_path.is_file() else None
        ),
        client_imports=(f"{definition.static_url}/{client_name}?v={client_hash}",),
        stylesheets=stylesheets,
    )


def vite_client_url(
    origin: str,
    frames: "list[EntryFrame]",
    styles: list[Path],
) -> str:
    """
    Build the Vite URL that serves a controller's client entrypoint.

    :param origin: The Vite development server origin
    :param frames: The controller's layouts, view and error boundaries, in order
    :param styles: The stylesheets to include in the bundle
    :return: The client entrypoint URL
    """
    query = urlencode(
        [
            *(
                ("error" if frame.error else "view", frame.path.as_posix())
                for frame in frames
            ),
            *(("style", style.as_posix()) for style in styles),
        ]
    )
    return f"{origin}/@mountaineer/client?{query}"


def vite_stylesheets(frontend_root: Path) -> list[tuple[str, str]]:
    """
    Resolve development stylesheet URLs served by Vite.

    :param frontend_root: The root directory containing frontend sources
    :return: Pairs of Vite URLs and their source paths
    """
    payload = get_runtime_payload()
    if payload is None or payload.dev_server_origin is None:
        return []
    return [
        (
            f"{payload.dev_server_origin}/@fs/{style.as_posix()}?direct",
            style.as_posix(),
        )
        for style in vite_style_paths(frontend_root)
    ]


def vite_style_paths(frontend_root: Path) -> list[Path]:
    """
    Find source stylesheets while excluding generated and dependency directories.

    :param frontend_root: The root directory containing frontend sources
    :return: Absolute paths to the source stylesheets
    """
    ignored = {
        ".mountaineer",
        ".mountaineer-vite",
        "node_modules",
    }
    return [
        style.resolve()
        for style in sorted(frontend_root.rglob("*.css"))
        if not ignored.intersection(style.relative_to(frontend_root).parts)
    ]


def stylesheet_artifact_name(frontend_root: Path, style: Path) -> str:
    """
    Name of the file a production build compiles a source stylesheet into:
    its path relative to the frontend root with `/` replaced by `_`, so
    `app/main.css` becomes `app_main.css`.

    :param frontend_root: The root directory containing frontend sources
    :param style: Absolute path to the source stylesheet
    :return: The compiled stylesheet's path relative to the static directory
    """
    relative = style.resolve().relative_to(frontend_root.resolve())
    return "_".join(relative.with_suffix("").parts) + ".css"
