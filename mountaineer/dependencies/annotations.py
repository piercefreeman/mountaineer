import sys
from inspect import Parameter, Signature, getclosurevars, isclass, signature
from typing import Any, Callable, ForwardRef, get_type_hints

from mountaineer_di.annotations import _dependency_marker, _type_hint_target


def get_signature(func: Callable[..., Any]) -> Signature:
    """
    The signature of a callable, without failing on an annotation that names
    something which doesn't exist at runtime.

    """
    if sys.version_info >= (3, 14):
        from annotationlib import Format

        return signature(func, annotation_format=Format.FORWARDREF)
    return signature(func)


def get_parameter_annotations(func: Callable[..., Any]) -> dict[str, Any]:
    """
    The evaluated annotation of every parameter of a callable.

    Each parameter is evaluated on its own. With postponed annotations
    (`from __future__ import annotations`) a signature only holds strings, and
    one of them that can't be evaluated, like a return type that is imported
    under `TYPE_CHECKING`, must not take the others down with it: an
    `Annotated[..., Depends(guard)]` that stays a string is a guard nobody runs.

    An annotation that can't be evaluated is returned as it was declared. Test
    for these with `is_unresolved()`.

    """
    target = _type_hint_target(func)
    namespaces = _namespaces(target)
    # Not get_type_hints() on the function itself: it gives up on all of the
    # annotations once one of them fails, and before Python 3.11 it wraps the
    # annotation of a parameter that defaults to None in Optional[], which hides
    # the metadata of an Annotated[].
    hints = {
        name: _evaluate(annotation, namespaces)
        for name, annotation in _declared_annotations(target).items()
    }

    annotations: dict[str, Any] = {}
    for name, parameter in get_signature(func).parameters.items():
        # A signature that was assigned to the callable can declare parameters
        # that the function underneath doesn't have
        annotations[name] = _evaluate(hints.get(name, parameter.annotation), namespaces)
    return annotations


def get_return_annotation(func: Callable[..., Any]) -> Any:
    """
    The evaluated return annotation of a callable, or the annotation as it was
    declared if it can't be evaluated.

    """
    annotation = get_signature(func).return_annotation
    if not isinstance(annotation, str):
        return annotation
    return _evaluate(annotation, _namespaces(_type_hint_target(func)))


def get_resolved_signature(func: Callable[..., Any]) -> Signature:
    """
    The signature of a callable with its annotations evaluated, for a wrapper
    that can't be traced back to the module that the callable was defined in.

    """
    annotations = get_parameter_annotations(func)
    sig = get_signature(func)
    return sig.replace(
        parameters=[
            parameter.replace(annotation=annotations[name])
            for name, parameter in sig.parameters.items()
        ],
        return_annotation=get_return_annotation(func),
    )


def is_unresolved(annotation: Any) -> bool:
    return isinstance(annotation, (str, ForwardRef))


def is_subclass(annotation: Any, kind: type | tuple[type, ...]) -> bool:
    """
    Whether an annotation is a class of the given kind. Before Python 3.11 a generic
    like `list[str]` passes for a class, while issubclass() refuses it.

    """
    try:
        return isclass(annotation) and issubclass(annotation, kind)
    except TypeError:
        return False


def is_dependency(parameter: Parameter, annotation: Any) -> bool:
    return _dependency_marker(parameter, annotation) is not None


def isolate_dependency_only_function(
    original_fn: Callable[..., Any],
) -> Callable[..., Any]:
    """
    Create a function with only the `Depends` parameters of the original, to resolve
    these apart from the values that a caller passes in.

    """
    annotations = get_parameter_annotations(original_fn)
    sig = get_signature(original_fn)

    async def mock_fn(**deps: Any) -> Any:
        return None

    mock_fn.__signature__ = sig.replace(  # type: ignore
        parameters=[
            # Evaluated here, where the namespace of the original is at hand
            parameter.replace(annotation=annotations[name])
            for name, parameter in sig.parameters.items()
            if is_dependency(parameter, annotations[name])
        ]
    )
    return mock_fn


def strip_depends_from_signature(original_fn: Callable[..., Any]) -> Signature:
    """
    The signature of the original without its `Depends` parameters, so only the
    values that a caller passes in.

    """
    annotations = get_parameter_annotations(original_fn)
    sig = get_signature(original_fn)
    return sig.replace(
        parameters=[
            parameter
            if is_unresolved(annotations[name])
            else parameter.replace(annotation=annotations[name])
            for name, parameter in sig.parameters.items()
            if not is_dependency(parameter, annotations[name])
        ]
    )


def _namespaces(target: Any) -> dict[str, dict[str, Any]]:
    globalns = dict(getattr(target, "__globals__", {}))
    localns: dict[str, Any] = {}
    try:
        closure_vars = getclosurevars(target)
    except Exception:
        pass
    else:
        globalns.update(closure_vars.globals)
        localns.update(closure_vars.nonlocals)
    return {"globalns": globalns, "localns": localns}


def _declared_annotations(target: Any) -> dict[str, Any]:
    try:
        if sys.version_info >= (3, 14):
            from annotationlib import Format, get_annotations

            return dict(get_annotations(target, format=Format.FORWARDREF))
        return dict(getattr(target, "__annotations__", None) or {})
    except Exception:
        return {}


def _evaluate(annotation: Any, namespaces: dict[str, dict[str, Any]]) -> Any:
    if annotation is Parameter.empty:
        return annotation

    def carrier():
        pass

    # Evaluates strings, and the forward references within other annotations
    carrier.__annotations__ = {"value": annotation}
    try:
        return get_type_hints(carrier, include_extras=True, **namespaces)["value"]
    except Exception:
        return annotation
