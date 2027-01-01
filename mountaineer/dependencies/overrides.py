from typing import Any, Callable

from fastapi import Request


def get_dependency_overrides(
    request: Request | None,
) -> dict[Callable[..., Any], Callable[..., Any]] | None:
    """
    The `app.dependency_overrides` of the FastAPI app that serves this request. FastAPI
    applies these to the endpoints that it resolves itself, so we need to do the same
    wherever we resolve dependencies manually.

    """
    if request is None:
        return None
    return getattr(request.scope.get("app"), "dependency_overrides", None)
