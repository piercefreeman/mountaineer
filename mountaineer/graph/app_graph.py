from dataclasses import dataclass, field
from inspect import Parameter, signature, unwrap
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Callable, Type, get_args, get_origin

from fastapi import APIRouter, params as fastapi_params
from inflection import underscore

from mountaineer.actions.fields import FunctionMetadata
from mountaineer.controller import ControllerBase
from mountaineer.controller_layout import LayoutControllerBase
from mountaineer.logging import LOGGER
from mountaineer.paths import ManagedViewPath

if TYPE_CHECKING:
    from mountaineer.frontend import FrontendEntry


ERROR_BOUNDARY_FILE = "error.tsx"


@dataclass(frozen=True)
class EntryFrame:
    """
    One module a page's client bundle renders: a layout, the page itself, or
    an error.tsx that the bundle wraps in an error boundary.

    """

    path: Path
    error: bool = False


@dataclass(kw_only=True)
class ControllerRoute:
    router: APIRouter

    # URL prefix to the root of the server
    url_prefix: str

    view_route: Callable
    """
    Dynamically generated function that actually renders the html content
    This is a hybrid between render() and _generate_html()

    """

    render_router: APIRouter | None
    """
    Render router is provided for all pages, only None for layouts that can't
    be independently rendered as a webpage

    """


@dataclass(kw_only=True)
class ControllerDefinition:
    controller: ControllerBase
    route: ControllerRoute | None
    view_path: ManagedViewPath
    view_root: ManagedViewPath
    static_url: str
    build_enabled: bool
    development_enabled: bool
    frontend: "FrontendEntry | None" = None

    graph: "AppGraph"
    """
    Back-reference to the parent graph that this controller belongs to.
    """

    parent: "ControllerDefinition | None" = None
    """
    Parent layout controller that this controller is a child of.
    """

    children: list["ControllerDefinition"] = field(default_factory=list)
    """
    Child layout controllers that this layout controller modifies.
    """

    render_aliases: dict[str, dict[str, str]] = field(default_factory=dict)
    """
    Parameters of parent layouts that this controller's route resolves under
    another name, because the controller has a parameter of its own with the
    same name that is resolved differently. Maps the layout's class name to
    {name in the layout's render(): name in this controller's route}.
    """

    def get_url_for_metadata(self, metadata: FunctionMetadata):
        if not self.route:
            raise ValueError(
                f"Controller {self.controller} has no route. This should never happen."
            )

        return f"{self.route.url_prefix}/{metadata.function_name.strip('/')}"

    def get_parents(self):
        parents: list[ControllerDefinition] = []
        current_node: ControllerDefinition | None = self
        while current_node is not None:
            parents.append(current_node)
            current_node = current_node.parent
        return parents

    def get_entry_frames(self) -> list[EntryFrame]:
        """
        The modules this controller's page renders, outermost first: each
        layout above it, then its own view. An error.tsx goes just inside the
        layout of the folder it sits in, so it catches errors from that
        folder's page and nested folders while the folder's layout keeps
        rendering around the error UI.

        """
        chain = self.get_parents()
        chain.reverse()
        *layouts, view = chain

        # Plain paths: before Python 3.12, resolve() on a ManagedViewPath
        # returns one without the view root links its other methods rely on.
        root = Path(self.view_root).resolve()
        view_path = Path(view.view_path).resolve()
        view_folder = view_path.parent
        view_is_layout = isinstance(view.controller, LayoutControllerBase)
        layout_paths = [Path(layout.view_path).resolve() for layout in layouts]
        layouts_by_folder = {path.parent: path for path in layout_paths}

        # Folders between the views root and the view, outermost first. The
        # root itself holds neither layouts nor error boundaries.
        folders = [
            folder
            for folder in reversed([view_folder, *view_folder.parents])
            if folder != root and folder.is_relative_to(root)
        ]

        frames: list[EntryFrame] = []
        for folder in folders:
            layout_path = layouts_by_folder.pop(folder, None)
            if layout_path is not None:
                frames.append(EntryFrame(path=layout_path))
            error_path = folder / ERROR_BOUNDARY_FILE
            if error_path.exists() and not (view_is_layout and folder == view_folder):
                frames.append(EntryFrame(path=error_path, error=True))

        if layouts_by_folder:
            raise ValueError(
                f"Layouts {sorted(map(str, layouts_by_folder.values()))} wrap "
                f"{view_path} but aren't in a folder above it within {root}"
            )

        frames.append(EntryFrame(path=view_path))
        return frames

    def clear_frontend(self, recursive: bool = True):
        self.frontend = None

        if recursive:
            for child in self.children:
                child.clear_frontend(recursive=True)


class AppGraph:
    """
    Defined API that represents the graph of the app. Since controllers are arranged
    in a layout view with some parents and children, this class allows for easy
    traversal of the app.

    """

    controllers: list[ControllerDefinition]
    """
    Mounted controllers that are used to render the web application. Add
    a new one through `.register()`.

    """

    def __init__(self):
        self.controllers: list[ControllerDefinition] = []

    def register(
        self,
        controller: ControllerBase,
        route: ControllerRoute | None,
        *,
        view_path: ManagedViewPath,
        view_root: ManagedViewPath,
        static_url: str,
        build_enabled: bool,
        development_enabled: bool,
    ):
        controller_definition: ControllerDefinition | None = None

        # Layout controllers are unique - if we're re-registering a layout controller,
        # it's likely because we have a concrete implementation of a synthetic controller that
        # we created based on the disk hierarchy alone
        #
        # Compare real paths: the synthetic controller is registered under the
        # resolved layout path, which differs from the declared one when the
        # view root is reached through a symlink.
        if isinstance(controller, LayoutControllerBase):
            real_view_path = Path(view_path).resolve()
            for definition in self.controllers:
                if Path(definition.view_path).resolve() == real_view_path:
                    controller_definition = definition
                    break

        if not controller_definition:
            controller_definition = ControllerDefinition(
                controller=controller,
                route=route,
                graph=self,
                view_path=view_path,
                view_root=view_root,
                static_url=static_url,
                build_enabled=build_enabled,
                development_enabled=development_enabled,
            )
            self.controllers.append(controller_definition)

        # All the attributes even if we didn't find one
        controller_definition.controller = controller
        controller_definition.route = route
        controller_definition.graph = self
        controller_definition.view_path = view_path
        controller_definition.view_root = view_root
        controller_definition.static_url = static_url
        controller_definition.build_enabled = build_enabled
        controller_definition.development_enabled = development_enabled
        controller._definition = controller_definition
        return controller_definition

    def link_controllers(
        self, parent: ControllerDefinition, child: ControllerDefinition
    ):
        # This doesn't guarantee that the structure won't become a cyclic graph, but it's a good
        # and fast first-pass check that future graph traversal code won't loop indefinitely.
        if parent == child:
            raise ValueError("Parent and child cannot be the same controller")

        parent.children.append(child)
        child.parent = parent

        LOGGER.debug(
            f"Will link {parent.controller.__class__.__name__} -> {child.controller.__class__.__name__}"
        )

    def get_definitions_for_cls(
        self, cls: Type[ControllerBase]
    ) -> list[ControllerDefinition]:
        """
        Get all controller definitions for a given controller class. We use name here
        since a lot of dependent logic is parameterized on the name (linkGenerator, etc).

        """
        return [
            controller_definition
            for controller_definition in self.controllers
            if controller_definition.controller.__class__.__name__ == cls.__name__
        ]

    def merge_hierarchy_signatures(self, controller_definition: ControllerDefinition):
        # We should:
        # Update _this_ controller with anything in the above hierarchy (known layout controllers)
        # Update _child_ controller with this view (in the case that this definition is
        # a layout controller)

        def explore_children(current_node: ControllerDefinition):
            for child in current_node.children:
                yield child
                yield from explore_children(child)

        def explore_parents(current_node: ControllerDefinition):
            while current_node.parent is not None:
                yield current_node.parent
                current_node = current_node.parent

        parents = list(explore_parents(controller_definition))
        children = list(explore_children(controller_definition))

        parent_controllers = [node.controller for node in parents if node.controller]
        children_controllers = [node.controller for node in children if node.controller]

        parent_definitions = [
            controller_definition
            for controller_definition in self.controllers
            if controller_definition.controller in parent_controllers
        ]
        child_definitions = [
            controller_definition
            for controller_definition in self.controllers
            if controller_definition.controller in children_controllers
        ]

        updated_definitions: list[ControllerDefinition | None] = []

        for parent in parent_definitions:
            updated_definitions.append(
                self._merge_render_signatures(
                    controller_definition,
                    reference_controller=parent,
                )
            )
        for child in child_definitions:
            updated_definitions.append(
                self._merge_render_signatures(
                    child,
                    reference_controller=controller_definition,
                )
            )

        # Remove duplicates by in-memory hash because the actual objects are not hashable
        unique_updated: dict[int, ControllerDefinition] = {}
        for updated_definition in updated_definitions:
            if updated_definition is None:
                continue
            unique_updated[id(updated_definition)] = updated_definition

        return list(unique_updated.values())

    def _merge_render_signatures(
        self,
        target_controller: ControllerDefinition,
        *,
        reference_controller: ControllerDefinition,
    ):
        """
        Collects the signature from the "reference_controller" and replaces the active target_controller's
        render endpoint with this new signature. We require all these new parameters to be kwargs so they
        can be injected into the render function by name alone.

        """
        if not reference_controller.route or not target_controller.route:
            return

        reference_signature = _resolved_signature(reference_controller)
        target_signature = _resolved_signature(target_controller)

        reference_parameters = reference_signature.parameters.values()
        target_parameters = list(target_signature.parameters.values())

        # For any additional arguments provided by the reference, inject them into
        # the target controller
        target_names = {parameter.name for parameter in target_parameters}
        reference_name = reference_controller.controller.__class__.__name__

        for parameter in reference_parameters:
            injected = parameter.replace(kind=Parameter.KEYWORD_ONLY)

            if parameter.name in target_signature.parameters:
                target_parameter = target_signature.parameters[parameter.name]

                # Declared the same way in both, so one resolved value is
                # correct for both of them
                if _resolve_identically(target_parameter, parameter):
                    continue

                if _is_dependency(parameter):
                    # The reference resolves this value through its own dependency.
                    # Sharing the target's value would let the target replace it:
                    # a page's {user_id} path parameter would stand in for a
                    # layout's user_id = Depends(require_user). Resolve it under
                    # a name of its own instead.
                    alias = (
                        f"mountaineer_{underscore(reference_name)}__{parameter.name}"
                    )
                    target_controller.render_aliases.setdefault(reference_name, {})[
                        parameter.name
                    ] = alias
                    injected = injected.replace(name=alias)
                elif (
                    target_parameter.annotation != parameter.annotation
                    or _is_request_field(parameter)
                    or _is_request_field(target_parameter)
                ):
                    raise TypeError(
                        f"Duplicate parameter {parameter.name} in {target_controller.controller} and {reference_controller.controller}.\n"
                        f"Conflicting types: {_describe(target_parameter)} vs {_describe(parameter)}"
                    )
                else:
                    # Plain parameters of the same type: the target wins
                    continue

            if injected.name not in target_names:
                target_parameters.append(injected)
                target_names.add(injected.name)

        target_controller.route.view_route.__signature__ = target_signature.replace(  # type: ignore
            parameters=target_parameters
        )

        return target_controller


def _resolved_signature(definition: ControllerDefinition):
    """
    Signature of the controller's view route, with the annotations that are written as
    strings (like all of them are with `from __future__ import annotations`) evaluated in
    the module of the controller. Once merged into the signature of another controller
    they'd be looked up in the wrong module, and a dependency declared through Annotated
    wouldn't be recognized as one.

    """
    assert definition.route
    view_signature = signature(definition.route.view_route)
    namespace = getattr(unwrap(definition.controller.render), "__globals__", {})

    def resolve(parameter: Parameter):
        if not isinstance(parameter.annotation, str):
            return parameter
        try:
            annotation = eval(parameter.annotation, namespace)
        except Exception:
            # Typically a type that's only imported for type checking. Leave it
            # for FastAPI to deal with.
            return parameter
        return parameter.replace(annotation=annotation)

    return view_signature.replace(
        parameters=[
            resolve(parameter) for parameter in view_signature.parameters.values()
        ]
    )


def _annotation_markers(parameter: Parameter):
    if get_origin(parameter.annotation) is Annotated:
        return list(get_args(parameter.annotation)[1:])
    return []


def _is_dependency(parameter: Parameter):
    """
    Whether FastAPI resolves this parameter by calling a dependency, instead
    of reading it from the request.

    """
    return any(
        isinstance(marker, fastapi_params.Depends)
        for marker in [parameter.default, *_annotation_markers(parameter)]
    )


def _is_request_field(parameter: Parameter):
    """
    Whether this parameter names where in the request it is read from, like
    Header() or Cookie().

    """
    return any(
        isinstance(marker, fastapi_params.Param | fastapi_params.Body)
        for marker in [parameter.default, *_annotation_markers(parameter)]
    )


def _same_marker(first, second):
    if first is second:
        return True
    if type(first) is not type(second):
        return False
    try:
        if first == second:
            return True
    except Exception:
        pass
    # Query(), Header() and the like compare by identity, but describe
    # everything about themselves in their repr
    if isinstance(first, fastapi_params.Param | fastapi_params.Body):
        return repr(first) == repr(second)
    return False


def _resolve_identically(first: Parameter, second: Parameter):
    first_markers = _annotation_markers(first)
    second_markers = _annotation_markers(second)
    first_type = get_args(first.annotation)[0] if first_markers else first.annotation
    second_type = (
        get_args(second.annotation)[0] if second_markers else second.annotation
    )
    return (
        first_type == second_type
        and len(first_markers) == len(second_markers)
        and all(map(_same_marker, first_markers, second_markers))
        and _same_marker(first.default, second.default)
    )


def _describe(parameter: Parameter):
    if parameter.default is Parameter.empty:
        return f"{parameter.annotation}"
    return f"{parameter.annotation} = {parameter.default!r}"
