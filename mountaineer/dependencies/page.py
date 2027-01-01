from contextlib import asynccontextmanager
from inspect import isclass
from typing import Any, Callable

from fastapi import BackgroundTasks, Request, Response
from fastapi.security import SecurityScopes
from mountaineer_di.annotations import _strip_annotated
from mountaineer_di.overrides import _callable_dependency_overrides
from mountaineer_di.request_parsing import _ResolvedParameter
from mountaineer_di.resolver_core import DependencyResolver
from starlette.requests import HTTPConnection

from mountaineer.dependencies.overrides import get_dependency_overrides


class PageDependencyResolver(DependencyResolver):
    """
    Resolves the dependencies of a page outside of a regular page load. These are written
    for FastAPI, so unlike the base resolver this supports the special parameters that
    FastAPI injects by their type.

    As on a page load, where we return a response of our own, headers that are set on
    the injected Response are dropped. Background tasks are accepted but never run.

    """

    def __init__(self, *args: Any, **kwargs: Any):
        super().__init__(*args, **kwargs)
        self._response = Response()
        self._background_tasks = BackgroundTasks()
        self._scopes: tuple[str, ...] = ()
        self._cache_by_scopes: dict[tuple[str, ...], dict[Callable[..., Any], Any]] = {
            self._scopes: self._cache
        }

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
    request: Request,
):
    """
    Equivalent of `get_function_dependencies` for the function that serves a page.

    """
    resolver = PageDependencyResolver(
        request=request,
        path=url,
        dependency_overrides={
            **_callable_dependency_overrides(callable),
            **(get_dependency_overrides(request) or {}),
        },
    )
    try:
        yield await resolver.build_call_kwargs(callable)
    except BaseException as e:
        if not await resolver.exit(type(e), e, e.__traceback__):
            raise
    else:
        await resolver.close()
