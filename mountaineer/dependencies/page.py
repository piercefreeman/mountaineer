from contextlib import asynccontextmanager
from inspect import Parameter, isclass
from typing import Any, Callable

from fastapi import BackgroundTasks, Request, Response
from fastapi.security import SecurityScopes
from mountaineer_di.annotations import _dependency_marker, _strip_annotated
from mountaineer_di.overrides import _callable_dependency_overrides
from mountaineer_di.request_parsing import _ResolvedParameter
from mountaineer_di.resolver_core import DependencyResolver
from starlette.requests import HTTPConnection

from mountaineer.dependencies.annotations import (
    get_parameter_annotations,
    get_signature,
    is_unresolved,
)
from mountaineer.dependencies.overrides import get_dependency_overrides


class PageDependencyResolver(DependencyResolver):
    """
    Resolves dependencies wherever Mountaineer does so itself instead of FastAPI: the
    page dependencies that guard a sideeffect, the dependencies of a streaming
    passthrough, and `get_function_dependencies`.

    Dependencies are written for FastAPI, so unlike the base resolver this supports the
    special parameters that FastAPI injects by their type. It also never resolves a
    parameter more leniently than FastAPI would: a dependency that refuses a request on
    a page load has to refuse it here as well.

    As on a page load, where we return a response of our own, headers that are set on
    the injected Response are dropped. Background tasks are accepted but never run.

    """

    def __init__(
        self,
        initial_kwargs: dict[str, Any] | None = None,
        **kwargs: Any,
    ):
        super().__init__(initial_kwargs, **kwargs)
        # The base resolver passes the request to every parameter that is called
        # `request`, whatever that parameter declares. One that declares a dependency,
        # like `request: Annotated[Request, Depends(authed_request)]`, would never run
        # it. The request is injected by its type instead, as FastAPI does.
        if "request" not in (initial_kwargs or {}):
            self._provided_kwargs.pop("request", None)
        self._response = Response()
        self._background_tasks = BackgroundTasks()
        self._scopes: tuple[str, ...] = ()
        self._cache_by_scopes: dict[tuple[str, ...], dict[Callable[..., Any], Any]] = {
            self._scopes: self._cache
        }

    async def build_call_kwargs(self, func: Callable[..., Any]) -> dict[str, Any]:
        annotations = get_parameter_annotations(func)
        func_name = getattr(func, "__name__", func.__class__.__name__)

        call_kwargs: dict[str, Any] = {}
        for name, parameter in get_signature(func).parameters.items():
            if parameter.kind in (Parameter.VAR_POSITIONAL, Parameter.VAR_KEYWORD):
                continue
            if parameter.kind is Parameter.POSITIONAL_ONLY:
                raise TypeError(
                    f"Positional-only parameter '{name}' for {func_name} is not "
                    "supported because dependency resolution passes values by keyword"
                )

            # Only the values that the caller of the resolver passed in explicitly
            if name in self._provided_kwargs:
                call_kwargs[name] = self._provided_kwargs[name]
                continue

            annotation = annotations[name]
            marker = _dependency_marker(parameter, annotation)
            if marker is not None:
                call_kwargs[name] = await self._resolve_dependency(
                    marker=marker, parameter=parameter, annotation=annotation
                )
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

        special_type = _strip_annotated(annotation)
        if isclass(special_type):
            if special_type is HTTPConnection:
                return _ResolvedParameter(found=True, value=self._request)
            if issubclass(special_type, Response):
                return _ResolvedParameter(found=True, value=self._response)
            if issubclass(special_type, BackgroundTasks):
                return _ResolvedParameter(found=True, value=self._background_tasks)
            if issubclass(special_type, SecurityScopes):
                return _ResolvedParameter(
                    found=True, value=SecurityScopes(scopes=list(self._scopes))
                )
        return await super()._resolve_non_dependency_parameter(
            parameter=parameter, annotation=annotation
        )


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
