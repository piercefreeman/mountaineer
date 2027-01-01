"""
How the routes of a Mountaineer app resolve their dependencies.

FastAPI reads the signature of an endpoint to know which parameters a request
carries, and it also runs every `Depends` that it finds there. We only want the
first half. Dependencies are run by our own resolver on every route, so that a
guard behaves the same on a page load, an action, and the page that a sideeffect
reloads.

FastAPI therefore gets a declaration of each dependency in place of the real one:
a function with the same parameters that does nothing but record the values
FastAPI parsed for them. The request is still validated and documented by FastAPI
exactly as before. Our resolver then runs the real dependencies with those values.

FastAPI doesn't call an endpoint for a request that it couldn't validate. The
dependencies still get to refuse that request first, as they do in FastAPI, where
a guard that raises a 401 comes before the report of an invalid parameter.

"""

from collections.abc import Mapping
from inspect import Parameter, Signature, isawaitable, unwrap
from typing import Any, Callable, Coroutine, Iterator

from fastapi import BackgroundTasks, Depends, FastAPI, Request, Response, Security
from fastapi.exceptions import RequestValidationError
from fastapi.responses import StreamingResponse
from fastapi.routing import APIRoute
from fastapi.security.base import SecurityBase
from mountaineer_di.annotations import (
    _callable_from_annotation,
    _dependency_marker,
    _strip_annotated,
)
from mountaineer_di.overrides import _callable_dependency_overrides
from starlette.types import Receive, Scope, Send

from mountaineer.dependencies.annotations import (
    get_parameter_annotations,
    get_return_annotation,
    get_signature,
    is_subclass,
    is_unresolved,
)
from mountaineer.dependencies.overrides import get_dependency_overrides
from mountaineer.dependencies.page import PARSED_SCOPE_KEY, PageDependencyResolver

REQUEST_PARAMETER = "__mountaineer_request__"
RESPONSE_PARAMETER = "__mountaineer_response__"
BACKGROUND_PARAMETER = "__mountaineer_background_tasks__"

_DECLARATION_OF = "__mountaineer_declaration_of__"
_REFUSE = "__mountaineer_refuse__"
_RESOLVED_SCOPE_KEY = "mountaineer.dependencies_resolved"

# One declaration per dependency, so FastAPI parses the parameters of a dependency
# that is used in several places once, as it would for the dependency itself.
_declarations: dict[Callable[..., Any], Callable[..., Any]] = {}


def serve_with_dependencies(endpoint: Callable[..., Any]) -> Callable[..., Any]:
    """
    Wrap an endpoint so that its dependencies are run by our resolver instead of
    by FastAPI. FastAPI sees the same parameters on the result as it did on the
    endpoint.

    """
    parameters, dependency_names = _declare_parameters(endpoint)
    if not dependency_names:
        return endpoint

    signature = get_signature(endpoint)
    dependencies_only = _dependencies_only(endpoint, dependency_names)
    request_name = _special_parameter(parameters, Request, REQUEST_PARAMETER)
    response_name = _special_parameter(parameters, Response, RESPONSE_PARAMETER)
    background_name = _special_parameter(
        parameters, BackgroundTasks, BACKGROUND_PARAMETER
    )

    def get_overrides(request: Request) -> dict[Callable[..., Any], Callable[..., Any]]:
        return {
            **_callable_dependency_overrides(endpoint),
            **(get_dependency_overrides(request) or {}),
        }

    async def refuse(request: Request) -> None:
        """
        Run the dependencies for a request that FastAPI has found to be invalid, for
        the ones among them that refuse it.

        """
        resolver = PageDependencyResolver(
            request=request,
            parsed=request.scope.get(PARSED_SCOPE_KEY),
            parsed_only=True,
            dependency_overrides=get_overrides(request),
        )
        try:
            await resolver.build_call_kwargs(dependencies_only)
        except RequestValidationError:
            # Not news: the caller reports the request as invalid
            await resolver.close()
        except BaseException as e:
            await resolver.exit(type(e), e, e.__traceback__)
            raise
        else:
            await resolver.close()

    async def served(**values: Any) -> Any:
        request: Request = values[request_name]
        request.scope[_RESOLVED_SCOPE_KEY] = True
        resolver = PageDependencyResolver(
            request=request,
            # The ones that FastAPI sends: it adds the headers and cookies that a
            # dependency sets, and runs the tasks that one schedules
            response=values[response_name],
            background_tasks=values[background_name],
            parsed=request.scope.get(PARSED_SCOPE_KEY),
            dependency_overrides=get_overrides(request),
        )
        # What the declarations returned, and the parameters that we added
        for name in (
            *dependency_names,
            REQUEST_PARAMETER,
            RESPONSE_PARAMETER,
            BACKGROUND_PARAMETER,
        ):
            values.pop(name, None)

        try:
            resolved = await resolver.build_call_kwargs(dependencies_only)
            result = endpoint(**values, **resolved)
            if isawaitable(result):
                result = await result
        except BaseException as e:
            await resolver.exit(type(e), e, e.__traceback__)
            raise

        if isinstance(result, DependencyStreamingResponse):
            # Still reads from its dependencies while it's sent
            result.resolver = resolver
        else:
            await resolver.close()
        return result

    for attribute in ("__name__", "__qualname__", "__doc__", "__module__"):
        if hasattr(endpoint, attribute):
            setattr(served, attribute, getattr(endpoint, attribute))
    setattr(served, _REFUSE, refuse)
    served.__signature__ = Signature(  # type: ignore
        parameters,
        return_annotation=get_return_annotation(endpoint)
        if signature.return_annotation is not Signature.empty
        else Signature.empty,
    )
    return served


class DependencyRoute(APIRoute):
    """
    Route for the endpoints of `serve_with_dependencies`.

    """

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()
        refuse = getattr(self.endpoint, _REFUSE, None)
        if refuse is None:
            return handler

        async def handle(request: Request) -> Response:
            try:
                return await handler(request)
            except RequestValidationError:
                if not request.scope.get(_RESOLVED_SCOPE_KEY):
                    await refuse(request)
                raise

        return handle


class DependencyStreamingResponse(StreamingResponse):
    """
    Streaming response whose dependencies stay alive until it has been sent, since
    the body is still produced from them after the endpoint has returned.

    This also covers the case where the body never gets to run, like a client that
    disconnects before the first chunk is sent.

    """

    resolver: PageDependencyResolver | None = None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        except BaseException as e:
            if self.resolver:
                await self.resolver.exit(type(e), e, e.__traceback__)
            raise
        else:
            if self.resolver:
                await self.resolver.close()


class DeclarationOverrides:
    """
    Stands in for the FastAPI app where its routes look up `dependency_overrides`.

    FastAPI looks for an override of what it was given, which is the declaration.
    When the dependency behind it is overridden it has to parse the parameters of
    the replacement instead, like the required header that a test replaces with a
    fixed user.

    """

    def __init__(self, app: FastAPI):
        self._app = app

    @property
    def dependency_overrides(self) -> "Mapping[Callable[..., Any], Callable[..., Any]]":
        return _DeclaredOverrides(self._app.dependency_overrides)


class _DeclaredOverrides(Mapping[Callable[..., Any], Callable[..., Any]]):
    def __init__(self, overrides: dict[Callable[..., Any], Callable[..., Any]]):
        self._overrides = overrides

    def __getitem__(self, call: Callable[..., Any]) -> Callable[..., Any]:
        dependency = getattr(call, _DECLARATION_OF, None)
        if dependency is None:
            return self._overrides[call]
        return _declare_dependency(self._overrides[dependency])

    def __iter__(self) -> Iterator[Callable[..., Any]]:
        return iter(self._overrides)

    def __len__(self) -> int:
        return len(self._overrides)


def _declare_parameters(func: Callable[..., Any]) -> tuple[list[Parameter], list[str]]:
    """
    The parameters of a function as FastAPI should see them, and the names of the
    ones that are dependencies.

    """
    annotations = get_parameter_annotations(func)
    func_name = getattr(func, "__name__", func.__class__.__name__)

    parameters: list[Parameter] = []
    dependency_names: list[str] = []
    for name, parameter in get_signature(func).parameters.items():
        if parameter.kind in (Parameter.VAR_POSITIONAL, Parameter.VAR_KEYWORD):
            continue

        annotation = annotations[name]
        marker = _dependency_marker(parameter, annotation)
        if marker is None:
            if is_unresolved(annotation):
                raise TypeError(
                    f"Unable to evaluate the annotation {annotation!r} of parameter"
                    f" '{name}' for {func_name}. Parameters are read at runtime, so"
                    " their types can't be imported under TYPE_CHECKING only."
                )
            # Values are passed by keyword, which also lets a parameter without a
            # default follow one with a default
            parameters.append(
                parameter.replace(kind=Parameter.KEYWORD_ONLY, annotation=annotation)
            )
            continue

        dependency = marker.dependency or _callable_from_annotation(annotation)
        if dependency is None:
            raise TypeError(
                f"Depends requires a dependency callable for parameter '{name}'"
            )

        declared: Callable[..., Any]
        if isinstance(unwrap(dependency), SecurityBase):
            # FastAPI documents a security scheme by finding it among the
            # dependencies. These only read a credential from the request, so it
            # does no harm that FastAPI runs them as well.
            declared = dependency
        else:
            declared = _declare_dependency(dependency)

        scopes = getattr(marker, "scopes", None)
        parameters.append(
            Parameter(
                name,
                Parameter.KEYWORD_ONLY,
                default=(
                    Security(declared, scopes=scopes, use_cache=marker.use_cache)
                    if scopes
                    else Depends(declared, use_cache=marker.use_cache)
                ),
                annotation=Any,
            )
        )
        dependency_names.append(name)

    return parameters, dependency_names


def _declare_dependency(dependency: Callable[..., Any]) -> Callable[..., Any]:
    """
    The function that FastAPI gets in place of a dependency. It has the parameters
    of the dependency, and hands the values that FastAPI parsed for them to the
    resolver that will run it.

    """
    existing = _declarations.get(dependency)
    if existing is not None:
        return existing

    own_names: list[str] = []

    request_names: list[str] = []

    async def declaration(**values: Any) -> None:
        request: Request = values[request_names[0]]
        request.scope.setdefault(PARSED_SCOPE_KEY, {})[dependency] = {
            name: values[name] for name in own_names if name in values
        }

    declaration.__name__ = getattr(dependency, "__name__", type(dependency).__name__)
    setattr(declaration, _DECLARATION_OF, dependency)
    # Registered before its parameters are read, in case one of them leads back here
    _declarations[dependency] = declaration

    try:
        parameters, dependency_names = _declare_parameters(dependency)
    except BaseException:
        del _declarations[dependency]
        raise

    own_names.extend(
        parameter.name
        for parameter in parameters
        if parameter.name not in dependency_names
    )
    request_names.append(_special_parameter(parameters, Request, REQUEST_PARAMETER))
    declaration.__signature__ = Signature(parameters)  # type: ignore
    return declaration


def _special_parameter(parameters: list[Parameter], kind: type, fallback: str) -> str:
    """
    The name of the parameter that FastAPI injects a value of this type into, which
    is added if the function doesn't ask for one itself. FastAPI fills a single
    parameter of each of these types.

    """
    declared = [
        parameter.name
        for parameter in parameters
        if is_subclass(_strip_annotated(parameter.annotation), kind)
    ]
    if declared:
        return declared[-1]
    parameters.append(Parameter(fallback, Parameter.KEYWORD_ONLY, annotation=kind))
    return fallback


def _dependencies_only(
    func: Callable[..., Any], dependency_names: list[str]
) -> Callable[..., Any]:
    annotations = get_parameter_annotations(func)
    signature = get_signature(func)

    async def dependencies(**values: Any) -> None:
        return None

    dependencies.__name__ = getattr(func, "__name__", func.__class__.__name__)
    dependencies.__signature__ = Signature(  # type: ignore
        [
            signature.parameters[name].replace(
                kind=Parameter.KEYWORD_ONLY, annotation=annotations[name]
            )
            for name in dependency_names
        ]
    )
    return dependencies
