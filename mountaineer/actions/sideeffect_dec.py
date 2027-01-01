from contextlib import asynccontextmanager
from datetime import date, datetime, time
from decimal import Decimal
from enum import Enum
from functools import partial, wraps
from inspect import Parameter, isawaitable, signature
from typing import (
    TYPE_CHECKING,
    Any,
    Callable,
    Concatenate,
    Coroutine,
    Iterator,
    ParamSpec,
    Type,
    TypeVar,
    overload,
)
from urllib.parse import parse_qsl, quote, unquote, urlencode, urlparse
from uuid import UUID

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.routing import BaseRoute, Match, Route, replace_params
from starlette.status import HTTP_400_BAD_REQUEST
from starlette.types import Scope

from mountaineer.actions.fields import (
    FunctionActionType,
    ResponseModelType,
    SideeffectResponseBase,
    SideeffectWrappedCallable,
    create_original_fn,
    extract_response_model_from_signature,
    format_final_action_response,
    init_function_metadata,
)
from mountaineer.controller_layout import LayoutControllerBase
from mountaineer.cropper import FunctionCropException, crop_function_for_return_keys
from mountaineer.dependencies.annotations import (
    get_parameter_annotations,
    get_signature,
    is_dependency,
)
from mountaineer.dependencies.page import get_page_dependencies
from mountaineer.exceptions import APIException
from mountaineer.logging import LOGGER
from mountaineer.render import FieldClassDefinition

if TYPE_CHECKING:
    from mountaineer.controller import ControllerBase
    from mountaineer.graph.app_graph import ControllerDefinition

P = ParamSpec("P")
R = TypeVar("R", bound=BaseModel | JSONResponse | None)
C = TypeVar("C")

# Scope values that describe the endpoint of the action, not the page that called it
ACTION_ROUTING_SCOPE = {"endpoint", "path_params", "route", "router"}


@overload
def sideeffect(
    *,
    reload: tuple[Any, ...] | None = None,
    response_model: Type[BaseModel] | None = None,  # deprecated
    exception_models: list[Type[APIException]] | None = None,
    experimental_render_reload: bool | None = None,
) -> Callable[
    [Callable[Concatenate[C, P], R | Coroutine[Any, Any, R]]],
    SideeffectWrappedCallable[C, P, R],
]:
    """
    @sideeffect decorator with options.
    """
    ...


@overload
def sideeffect(
    func: Callable[Concatenate[C, P], R | Coroutine[Any, Any, R]],
) -> SideeffectWrappedCallable[C, P, R]:
    """
    Simple @sideeffect, will use default options.
    """
    ...


def sideeffect(*args, **kwargs):  # type: ignore
    """
    Mark a function as causing a sideeffect to the data. This will force a reload of the full (or partial) server state
    and sync these changes down to the client page.

    Like passthroughs, @sideeffect accepts return values of None, BaseModel, or a JSONResponse if you need full flexibility
    on return headers and content structure. Unlike @passthrough, it does not allow you to provide a non-JSON response since we need
    to internally merge it with render() sideeffect update.

    ```python {{sticky: True}}
    from mountaineer import sideeffect, RenderBase, ControllerBase, Depends
    from iceaxe import DBConnection, select
    from iceaxe.mountaineer import DatabaseDependencies

    from myapp import models

    class ControllerRender(RenderBase):
        count: str

    class MyController(ControllerBase):
        async def render(
            self,
            db_connection: DBConnection = Depends(DatabaseDependencies.get_db_connection),
        ) -> ControllerRender:
            elements = await db_connection.exec(select(models.MyModel.id))
            return ControllerRender(count=len(elements))

        @sideeffect
        async def increment_count(
            self,
            db_connection: DBConnection = Depends(DatabaseDependencies.get_db_connection),
        ) -> None:
            new_model = models.MyModel()
            await db_connection.insert([new_model])

    ```

    :param exception_models: List of APIException subclasses that this function is known
        to throw. These will be parsed and available to frontend clients.
    :type exception_models: list[Type[APIException]] | None

    :param reload:

        If provided, will ONLY reload these fields on the client side. By default will reload all fields. Otherwise, why
        specify a sideeffect at all? Note that even if this is provided, we will still regenerate a fully full state on the server
        as if render() is called again. This parameter only controls the data that is streamed back to the client in order to help
        reduce bandwidth of data that won't be changed.

    :type reload: tuple[FieldClassDefinition, ...] | None

    :param experimental_render_reload:

        Experimental options. Disabled by default.<br/><br/>

        If True, will attempt to only execute the logic in render() that is required to calculate your
        `reload` parameters. Other logic will be short-circuited. If your render function has significant computation for other
        properties this can be a significant performance improvement. However, it is experimental and may not work in all cases.
        Logic that can stop render() early (raise, assert, try, with, loops, function calls) is kept, except for the
        statements that calculate nothing but the value of a field you're not reloading. If render() can't be cropped safely
        we log a warning and run the full render() instead.

    :type experimental_render_reload: bool

    :return: The response model to use for this endpoint. If a BaseModel is not provided (you pass
        a dictionary or a database object for instance), we will try to convert the response object
        into the proper JSON response based on your typehint.
    :rtype: BaseModel | None | fastapi.JSONResponse

    """

    def decorator_with_args(
        reload: tuple[FieldClassDefinition, ...] | None = None,
        response_model: Type[BaseModel] | None = None,
        exception_models: list[Type[APIException]] | None = None,
        experimental_render_reload: bool = False,
    ):
        def wrapper(func: Callable):
            passthrough_model, response_type = extract_response_model_from_signature(
                func, response_model
            )

            if response_type == ResponseModelType.ITERATOR_RESPONSE:
                raise ValueError(
                    "Sideeffect functions cannot return an iterator response. Use a normal response model instead."
                )

            original_sig = signature(func)
            function_needs_request = "request" in original_sig.parameters
            argument_names = _get_argument_names(func)

            # Must be delayed until we actually have a self reference
            # Keep a dictionary versus a single value, so we are able to support one
            # controller definition (and therefore a single @sideeffect decorator) being
            # subclassed multiple times
            render_fns: dict[Any, Callable] = {}

            @wraps(func)
            async def inner(self: "ControllerBase", *func_args, **func_kwargs):
                # Delay
                nonlocal render_fns
                render_fn = render_fns.get(self)
                if not render_fn:
                    render_fn = self.render
                    if experimental_render_reload and reload:
                        try:
                            render_fn = partial(
                                crop_function_for_return_keys(
                                    self.render, keys=[field.key for field in reload]
                                ),
                                self,
                            )
                        except FunctionCropException as e:
                            # Logged once per controller, since we cache the render function
                            LOGGER.warning(
                                f"experimental_render_reload can't safely crop {self.__class__.__name__}.render()"
                                f" for the sideeffect {metadata.function_name}(): {e}."
                                " Falling back to the full render() for this sideeffect, which runs"
                                " all of its logic."
                            )
                    render_fns[self] = render_fn

                # This shouldn't occur - but is necessary for typehinting
                if not render_fn:
                    raise ValueError(
                        "Unable to compute a valid render function for sideeffect"
                    )

                # Check if the original function expects a 'request' parameter
                request = func_kwargs.pop("request")
                if not request:
                    raise ValueError(
                        "Sideeffect function must have a 'request' parameter"
                    )

                if function_needs_request:
                    func_kwargs["request"] = request

                # What the caller asked the sideeffect to act on. The page is resolved
                # for these same values, whatever page the caller claims to be on.
                arguments = {
                    name: func_kwargs[name]
                    for name in argument_names
                    if name in func_kwargs
                }

                # Refuse the requests that can't load the page before the sideeffect
                # changes any state. These values are dropped again, since the ones that
                # we pass to render() have to reflect the changes of the sideeffect.
                async with get_render_parameters(self, request, arguments):
                    pass

                passthrough_values = func(self, *func_args, **func_kwargs)

                # If the original function is async, we now have an awaitable task
                if isawaitable(passthrough_values):
                    passthrough_values = await passthrough_values

                # We need to get the original function signature, and then call it with the request
                async with get_render_parameters(self, request, arguments) as values:
                    # Some render functions rely on the URL of the page to make different logic
                    # For this we rely on the Referrer header that is sent on the fetch(). Note that this
                    # referrer can be spoofed, so the caller can pick any path and query parameters. Resolving
                    # the render parameters runs the same dependencies as loading that page would, which
                    # validate that the caller has permission to access the data of that page.
                    server_data = render_fn(**values)
                    if isawaitable(server_data):
                        server_data = await server_data

                    # Following types ignored to support 3.10
                    final_payload: SideeffectResponseBase[Any] = {  # type: ignore
                        "sideeffect": server_data,
                        "passthrough": passthrough_values,
                    }
                    return format_final_action_response(final_payload)  # type: ignore

            # Update the signature of 'inner' to include 'request: Request'
            # We need to modify this to conform to the request parameters that are sniffed
            # when the component is mounted
            # https://github.com/tiangolo/fastapi/blob/a235d93002b925b0d2d7aa650b7ab6d7bb4b24dd/fastapi/dependencies/utils.py#L250
            sig = signature(inner)
            parameters = list(sig.parameters.values())
            if "request" not in sig.parameters:
                request_param = Parameter(
                    "request", Parameter.POSITIONAL_OR_KEYWORD, annotation=Request
                )
                parameters.insert(1, request_param)  # Insert after 'self'
            new_sig = sig.replace(parameters=parameters)
            inner.__wrapped__.__signature__ = new_sig  # type: ignore

            metadata = init_function_metadata(inner, FunctionActionType.SIDEEFFECT)
            metadata.reload_states = reload
            metadata.passthrough_model = passthrough_model
            metadata.exception_models += exception_models or []
            metadata.media_type = None  # Use the default json response type

            inner.original = create_original_fn(func)  # type: ignore
            return inner

        return wrapper

    if args and callable(args[0]):
        # It's used as @sideeffect without arguments
        func = args[0]
        return decorator_with_args()(func)
    else:
        # It's used as @sideeffect(xyz=2) with arguments
        return decorator_with_args(**kwargs)


@asynccontextmanager
async def get_render_parameters(
    controller: "ControllerBase",
    request: Request,
    arguments: dict[str, Any] | None = None,
):
    """
    render() components are allowed to have all of the same dependency injections
    that a normal endpoint does. This function parses the render function signature in
    the same way that FastAPI/Starlette do, so we're able to pretend as if a new request
    is coming into the view endpoint.

    This includes the dependencies of every layout above the controller. A layout's
    `Depends(require_admin)` guards the page on a regular page load, so it has to guard
    the data of that page here as well. Only the values that the controller's own
    render() accepts are returned.

    NOTE: We exclude calls to background tasks, since these are rarely intended for
    automatic calls to the rendering due to side-effects.

    :param arguments: The arguments of the sideeffect that is being called. Where the
        page has a path or query parameter of the same name, it is resolved for the
        value of the argument instead of the one in the Referer.

    """
    # Create a synthetic request object that we would use to access the core
    # html. This will be passed through the dependency resolution pipeline so to
    # render() it's indistinguishable from a real request and therefore will render
    # in the same way.
    # The referrer should capture the page that they're actually on
    referer = request.headers.get("referer")
    parsed_path = urlparse(referer or controller.url)
    view_request = Request(
        {
            # Keep everything that the server and middlewares know about the caller (session,
            # user, state, root path, etc.), since guards can depend on any of it. Only
            # leave out what routing the action itself has added.
            **{
                key: value
                for key, value in request.scope.items()
                if key not in ACTION_ROUTING_SCOPE
            },
            # ASGI servers percent-decode the path before it reaches the application, so
            # do the same for the one that we lift out of the referer
            "path": unquote(parsed_path.path),
            "raw_path": parsed_path.path.encode(),
            "query_string": parsed_path.query.encode(),
            "method": "GET",
        }
    )

    if not controller._definition:
        raise RuntimeError(
            "Controller definition is not set. This might indicate you're calling a"
            " sideeffect from outside of an AppController context."
        )

    # Follow starlette's original logic to resolve routes, since this provides us the necessary
    # metadata about URL paths. Unlike in the general-purpose URL resolution case, however,
    # we already know which route should be resolved so we can shortcut having to
    # match non-relevant paths.
    # https://github.com/encode/starlette/blob/5c43dde0ec0917673bb280bcd7ab0c37b78061b7/starlette/routing.py#L544
    render_url, route, child_scope = _resolve_render_route(
        controller, view_request.scope
    )
    if route is not None and child_scope is not None and arguments:
        # The caller picks the Referer. A guard like `require_member(org_id)` that
        # only saw `/orgs/1/settings` there would pass for a member of org 1, while
        # the sideeffect was called with `org_id=2`.
        child_scope = _apply_arguments(view_request, route, child_scope, arguments)
    if child_scope is not None:
        view_request.scope = {
            # Make sure we're populating the path params with some values
            # even if they're not extracted in either the view or the child definition
            "path_params": {},
            **view_request.scope,
            **child_scope,
        }

    # The signature of the view route merges the parameters of render() with those of all
    # the layouts above it. This is what FastAPI resolves for a regular page load.
    route = controller._definition.route
    render_names = signature(controller.render).parameters.keys()

    try:
        async with get_page_dependencies(
            callable=route.view_route if route else controller.render,
            url=render_url,
            request=view_request,
        ) as values:
            yield {
                name: value for name, value in values.items() if name in render_names
            }
    except RuntimeError as e:
        raise RuntimeError(
            f"Error occurred while resolving dependencies for render(): {controller}: {e}"
        ) from e


def _resolve_render_route(
    controller: "ControllerBase",
    scope: Scope,
) -> tuple[str | None, BaseRoute | None, Scope | None]:
    """
    Determine the URL template, the route and its matched scope (including path_params)
    that should be used to resolve the controller's render() for the given request scope.

    """
    definition = controller._definition
    if definition is None:
        raise RuntimeError(f"Controller definition is not set for {controller}")

    if isinstance(controller, LayoutControllerBase):
        # Layouts have no URL of their own. When rendered as part of a page, their render()
        # is resolved against the URL of that page, so path parameters declared by the page
        # route are available to the layout. Mirror that here by finding the page nested
        # under this layout that matches the referring URL.
        for page_definition in _iter_child_pages(definition):
            route, child_scope = _match_render_router(page_definition, scope)
            if child_scope is not None:
                return page_definition.controller.url, route, child_scope
        return None, None, None

    if not definition.route or definition.route.render_router is None:
        return controller.url, None, None

    route, child_scope = _match_render_router(definition, scope)
    if child_scope is None:
        raise RuntimeError(
            f"Render route {controller.url} did not match request path {scope.get('path')}"
        )
    return controller.url, route, child_scope


def _iter_child_pages(
    definition: "ControllerDefinition",
) -> Iterator["ControllerDefinition"]:
    """
    Depth-first traversal of the pages (and nested layouts) wrapped by a layout.

    """
    for child in definition.children:
        yield child
        yield from _iter_child_pages(child)


def _match_render_router(
    definition: "ControllerDefinition",
    scope: Scope,
) -> tuple[BaseRoute | None, Scope | None]:
    """
    Return the route and its child scope (including path_params) if the given page's
    render route fully matches the request scope, otherwise None.

    """
    if not definition.route or definition.route.render_router is None:
        return None, None

    for route in definition.route.render_router.routes:
        match, child_scope = route.matches(scope)
        if match == Match.FULL:
            return route, child_scope
    return None, None


def _get_argument_names(func: Callable) -> list[str]:
    """
    The parameters of a sideeffect that its caller provides a value for, as opposed
    to the ones that are injected.

    """
    annotations = get_parameter_annotations(func)
    return [
        name
        for index, (name, parameter) in enumerate(
            get_signature(func).parameters.items()
        )
        # Skip self
        if index > 0
        and name != "request"
        and not is_dependency(parameter, annotations[name])
    ]


def _apply_arguments(
    view_request: Request,
    route: BaseRoute,
    child_scope: Scope,
    arguments: dict[str, Any],
) -> Scope:
    """
    Point the request for the page at the values that the sideeffect was called with,
    for every path and query parameter of the page that shares its name with an
    argument. Returns the scope of the page route for the new path.

    """
    values = {
        name: text
        for name, value in arguments.items()
        if (text := _as_url_values(value)) is not None
    }
    scope = view_request.scope

    query = parse_qsl(scope["query_string"].decode(), keep_blank_values=True)
    shared = {name for name, _ in query} & values.keys()
    if shared:
        pairs = [(name, value) for name, value in query if name not in shared]
        pairs += [(name, value) for name in shared for value in values[name]]
        scope["query_string"] = urlencode(pairs).encode()

    path_params = child_scope.get("path_params", {})
    replaced = {
        # A path parameter holds one value
        name: values[name][-1]
        for name in path_params
        if name in values and values[name]
    }
    if not replaced or not isinstance(route, Route):
        return child_scope

    # The path that routes match against leaves out the prefix of an app that is
    # mounted below the root
    root_path = scope.get("root_path", "")
    route_path = scope["path"]
    if root_path and route_path.startswith(root_path):
        route_path = route_path[len(root_path) :]
    try:
        new_route_path, _ = replace_params(
            route.path_format, route.param_convertors, {**path_params, **replaced}
        )
    except (AssertionError, ValueError):
        # A value that can't be part of this page's URL, like one with a slash
        new_route_path = None

    if new_route_path is not None and new_route_path != route_path:
        new_path = scope["path"].removesuffix(route_path) + new_route_path
        scope["path"] = new_path
        scope["raw_path"] = quote(new_path).encode()
        match, child_scope = route.matches(scope)
        if match != Match.FULL:
            new_route_path = None

    if new_route_path is None:
        raise HTTPException(
            status_code=HTTP_400_BAD_REQUEST,
            detail=(
                "The arguments of this action don't match a page that it can"
                f" reload: {', '.join(sorted(replaced))}"
            ),
        )
    return child_scope


def _as_url_values(value: Any) -> list[str] | None:
    """
    An argument as it would be written in a URL, or None for the ones that can't be,
    like the model of a request body.

    """
    if isinstance(value, (list, tuple, set, frozenset)):
        items = [_as_url_values(item) for item in value]
        if any(item is None or len(item) != 1 for item in items):
            return None
        return [item[0] for item in items if item]
    if isinstance(value, Enum):
        return _as_url_values(value.value)
    if isinstance(value, bool):
        return ["true" if value else "false"]
    if isinstance(value, (datetime, date, time)):
        return [value.isoformat()]
    if isinstance(value, (str, int, float, Decimal, UUID)):
        return [str(value)]
    return None
