from contextlib import asynccontextmanager, contextmanager
from functools import partial
from inspect import (
    Parameter,
    isasyncgenfunction,
    isclass,
    iscoroutinefunction,
    isgeneratorfunction,
    unwrap,
)
from typing import Any, Callable

from fastapi import BackgroundTasks, Request, Response
from fastapi.concurrency import contextmanager_in_threadpool, run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.security import SecurityScopes
from fastapi.security.base import SecurityBase
from mountaineer_di.annotations import (
    _callable_from_annotation,
    _dependency_marker,
    _strip_annotated,
)
from mountaineer_di.overrides import _callable_dependency_overrides
from mountaineer_di.request_parsing import _ResolvedParameter
from mountaineer_di.resolver_core import DependencyResolver
from starlette.requests import HTTPConnection

from mountaineer.dependencies.annotations import (
    get_parameter_annotations,
    get_signature,
    is_subclass,
    is_unresolved,
)
from mountaineer.dependencies.overrides import get_dependency_overrides

PARSED_SCOPE_KEY = "mountaineer.parsed_parameters"
"""
Where a request keeps the parameters that FastAPI parsed for each dependency of
its route, by the dependency.

"""


class PageDependencyResolver(DependencyResolver):
    """
    Runs the dependencies of every page and action, of the page that a sideeffect
    reloads, and of `get_function_dependencies`.

    Dependencies are written for FastAPI, so unlike the base resolver this supports the
    special parameters that FastAPI injects by their type, and with a request it runs
    them the way FastAPI does. It never resolves a parameter more leniently than
    FastAPI would either.

    :param response: The response that FastAPI merges into the one that is sent. Without
        it, headers that a dependency sets on the injected Response are dropped.
    :param background_tasks: The tasks that FastAPI runs after the response. Without
        these, tasks that a dependency schedules are accepted but never run.
    :param parsed: The parameters that FastAPI has parsed from the request already, by
        the dependency that declares them. The ones that aren't in here are read from
        the request.
    :param parsed_only: Leave out the dependencies that FastAPI has parsed no parameters
        for, because the request didn't validate. Resolving fails with that validation
        error, unless one of the other dependencies refuses the request first.

    """

    def __init__(
        self,
        initial_kwargs: dict[str, Any] | None = None,
        *,
        response: Response | None = None,
        background_tasks: BackgroundTasks | None = None,
        parsed: dict[Callable[..., Any], dict[str, Any]] | None = None,
        parsed_only: bool = False,
        **kwargs: Any,
    ):
        super().__init__(initial_kwargs, **kwargs)
        self._parsed = parsed or {}
        self._parsed_only = parsed_only
        # The base resolver passes the request to every parameter that is called
        # `request`, whatever that parameter declares. One that declares a dependency,
        # like `request: Annotated[Request, Depends(authed_request)]`, would never run
        # it. The request is injected by its type instead, as FastAPI does.
        if "request" not in (initial_kwargs or {}):
            self._provided_kwargs.pop("request", None)
        self._response = response or Response()
        self._background_tasks = background_tasks or BackgroundTasks()
        self._scopes: tuple[str, ...] = ()
        self._cache_by_scopes: dict[tuple[str, ...], dict[Callable[..., Any], Any]] = {
            self._scopes: self._cache
        }

    async def build_call_kwargs(self, func: Callable[..., Any]) -> dict[str, Any]:
        annotations = get_parameter_annotations(func)
        func_name = getattr(func, "__name__", func.__class__.__name__)
        try:
            parsed = self._parsed.get(func, {})
        except TypeError:
            parsed = {}

        parameters: list[tuple[Parameter, Any, Any]] = []
        for name, parameter in get_signature(func).parameters.items():
            if parameter.kind in (Parameter.VAR_POSITIONAL, Parameter.VAR_KEYWORD):
                continue
            if parameter.kind is Parameter.POSITIONAL_ONLY:
                raise TypeError(
                    f"Positional-only parameter '{name}' for {func_name} is not "
                    "supported because dependency resolution passes values by keyword"
                )
            annotation = annotations[name]
            parameters.append(
                (parameter, annotation, _dependency_marker(parameter, annotation))
            )

        call_kwargs: dict[str, Any] = {}

        # Dependencies come before the function's own parameters, and one that can't
        # be resolved for an invalid request doesn't keep the next from running. Both
        # as in FastAPI, where a guard refuses a request before anyone is told which
        # of its parameters are invalid.
        invalid: RequestValidationError | None = None
        for parameter, annotation, marker in parameters:
            # Only the values that the caller of the resolver passed in explicitly
            if marker is None or parameter.name in self._provided_kwargs:
                continue
            try:
                call_kwargs[parameter.name] = await self._resolve_dependency(
                    marker=marker, parameter=parameter, annotation=annotation
                )
            except RequestValidationError as e:
                invalid = invalid or e
        if invalid is not None:
            raise invalid

        for parameter, annotation, marker in parameters:
            name = parameter.name
            if name in self._provided_kwargs:
                call_kwargs[name] = self._provided_kwargs[name]
                continue
            if marker is not None:
                continue

            if is_unresolved(annotation):
                # We can't tell what this parameter asks for, and it may well be a
                # dependency. Falling back to its default would skip a guard like
                # `_: Annotated[None, Depends(require_admin)] = None`.
                raise TypeError(
                    f"Unable to evaluate the annotation {annotation!r} of parameter"
                    f" '{name}' for {func_name}. Dependencies are resolved at runtime,"
                    " so the types of their parameters can't be imported under"
                    " TYPE_CHECKING only."
                )

            resolved = self._resolve_special_parameter(annotation)
            if not resolved.found and name in parsed:
                resolved = _ResolvedParameter(found=True, value=parsed[name])
            if not resolved.found:
                resolved = await self._resolve_non_dependency_parameter(
                    parameter=parameter, annotation=annotation
                )
            if resolved.found:
                call_kwargs[name] = resolved.value
                continue

            raise TypeError(f"Missing required parameter '{name}' for {func_name}")

        return call_kwargs

    async def _resolve_dependency(
        self, *, marker: Any, parameter: Any, annotation: Any
    ) -> Any:
        if self._parsed_only:
            dependency = marker.dependency or _callable_from_annotation(annotation)
            if dependency is not None:
                dependency = self._dependency_overrides.get(dependency, dependency)
                # Security schemes are left for FastAPI to run
                if dependency not in self._parsed and not isinstance(
                    unwrap(dependency), SecurityBase
                ):
                    raise RequestValidationError([])

        # Security(dependency, scopes=[...]) applies its scopes to everything below it. A
        # value that was resolved for other scopes can't be reused, because the dependency
        # has only checked those.
        previous = self._scopes
        added = [
            scope
            for scope in dict.fromkeys(getattr(marker, "scopes", None) or ())
            if scope not in previous
        ]
        self._scopes = (*previous, *added)
        self._cache = self._cache_by_scopes.setdefault(self._scopes, {})
        try:
            return await super()._resolve_dependency(
                marker=marker, parameter=parameter, annotation=annotation
            )
        finally:
            self._scopes = previous
            self._cache = self._cache_by_scopes[previous]

    async def _resolve_non_dependency_parameter(
        self, *, parameter: Any, annotation: Any
    ) -> _ResolvedParameter:
        if (
            parameter.name == "request"
            and annotation is Parameter.empty
            and self._request is not None
        ):
            # Without a type there is no dependency that this could bypass
            return _ResolvedParameter(found=True, value=self._request)

        resolved = self._resolve_special_parameter(annotation)
        if resolved.found:
            return resolved
        return await super()._resolve_non_dependency_parameter(
            parameter=parameter, annotation=annotation
        )

    def _resolve_special_parameter(self, annotation: Any) -> _ResolvedParameter:
        """
        The parameters that FastAPI injects by their type.

        """
        special_type = _strip_annotated(annotation)
        if self._request is not None and (
            special_type is HTTPConnection or is_subclass(special_type, Request)
        ):
            return _ResolvedParameter(found=True, value=self._request)
        if is_subclass(special_type, Response):
            return _ResolvedParameter(found=True, value=self._response)
        if is_subclass(special_type, BackgroundTasks):
            return _ResolvedParameter(found=True, value=self._background_tasks)
        if is_subclass(special_type, SecurityScopes):
            return _ResolvedParameter(
                found=True, value=SecurityScopes(scopes=list(self._scopes))
            )
        return _ResolvedParameter(found=False)

    async def _call_dependency(
        self, dependency: Callable[..., Any], kwargs: dict[str, Any]
    ) -> Any:
        if self._request is None:
            return await super()._call_dependency(dependency, kwargs)

        # For a request, dependencies run like they do in FastAPI: the ones that
        # aren't async go to the threadpool, so they can block without holding up
        # the event loop, and what they return is passed on as it is. The base
        # resolver would enter a returned context manager, and on its way out close
        # a client or a session that is shared between requests.
        target = _call_target(dependency)
        if isasyncgenfunction(target):
            return await self._stack.enter_async_context(
                asynccontextmanager(dependency)(**kwargs)
            )
        if isgeneratorfunction(target):
            return await self._stack.enter_async_context(
                contextmanager_in_threadpool(contextmanager(dependency)(**kwargs))
            )
        if iscoroutinefunction(target):
            return await dependency(**kwargs)
        return await run_in_threadpool(dependency, **kwargs)


def _call_target(dependency: Callable[..., Any]) -> Any:
    """
    The function that runs when a dependency is called, to tell how to call it.

    """
    target: Any = unwrap(dependency)
    while isinstance(target, partial):
        target = unwrap(target.func)
    if isclass(target) or hasattr(target, "__code__") or hasattr(target, "__func__"):
        return target
    # An instance of a class with __call__
    return unwrap(getattr(type(target), "__call__", target))


@asynccontextmanager
async def get_page_dependencies(
    *,
    callable: Callable[..., Any],
    url: str | None,
    request: Request | None,
    kwargs: dict[str, Any] | None = None,
    dependency_overrides: dict[Callable[..., Any], Callable[..., Any]] | None = None,
):
    """
    Resolve the dependencies of a function for a request, like the one that serves
    a page or an action.

    """
    resolver = PageDependencyResolver(
        kwargs,
        request=request,
        path=url,
        dependency_overrides={
            **_callable_dependency_overrides(callable),
            **(get_dependency_overrides(request) or {}),
            **(dependency_overrides or {}),
        },
    )
    try:
        values = await resolver.build_call_kwargs(callable)
    except BaseException as e:
        await resolver.exit(type(e), e, e.__traceback__)
        raise

    try:
        yield values
    except BaseException as e:
        if not await resolver.exit(type(e), e, e.__traceback__):
            raise
    else:
        await resolver.close()


@asynccontextmanager
async def get_function_dependencies(
    *,
    callable: Callable[..., Any],
    kwargs: dict[str, Any] | None = None,
    url: str | None = None,
    request: Request | None = None,
    dependency_overrides: dict[Callable[..., Any], Callable[..., Any]] | None = None,
):
    """
    Resolve the `Depends` parameters of a function outside of a FastAPI endpoint, like
    in a CLI command or a background job.

    :param callable: The function to resolve the dependencies of.
    :param kwargs: Values to pass in as they are, by the name of their parameter.
    :param url: Route template like `/items/{item_id}`, to read path parameters from
        the request.
    :param request: The request that dependencies may read from.
    :param dependency_overrides: Replacements for dependencies, by the original
        function.

    """
    async with get_page_dependencies(
        callable=callable,
        url=url,
        request=request,
        kwargs=kwargs,
        dependency_overrides=dependency_overrides,
    ) as values:
        yield values
