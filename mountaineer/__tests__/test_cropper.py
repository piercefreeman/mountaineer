import asyncio
from time import monotonic_ns

import pytest
from pydantic import BaseModel

from mountaineer.__tests__.common import calculate_primes
from mountaineer.cropper import FunctionCropException, crop_function_for_return_keys


class ExampleResponse(BaseModel):
    a: int
    b: int


def test_simple_sync_function():
    """
    Make sure that we successfully crop the AST to only compute
    logic necessary for our output
    """

    def example_function():
        x = 5
        y = 10
        a = x + y + calculate_primes(10000)
        b = x + calculate_primes(1000000)
        return {"a": a, "b": b}

    optimized_func = crop_function_for_return_keys(example_function, ["a"], locals())

    # Our raw function execution should be over 1s
    # Our optimized function should be less than 0.05s
    start = monotonic_ns()
    output_value = example_function()
    assert ((monotonic_ns() - start) / 1e9) > 1
    assert output_value == {"a": 1244, "b": 78503}

    start = monotonic_ns()
    output_value = optimized_func()
    assert ((monotonic_ns() - start) / 1e9) < 0.05
    assert output_value == {"a": 1244}


def test_conditional_sync_function():
    """
    Test our ability to parse if/else statements
    """

    def example_function(x: int):
        if x > 50:
            a = calculate_primes(10)
            b = calculate_primes(1000000)
        else:
            a = calculate_primes(0)
            b = calculate_primes(1000000)
        return {"a": a, "b": b}

    optimized_func = crop_function_for_return_keys(example_function, ["a"], locals())

    start = monotonic_ns()
    output_value = optimized_func(100)
    assert ((monotonic_ns() - start) / 1e9) < 0.05
    assert output_value == {"a": 4}

    start = monotonic_ns()
    output_value = optimized_func(0)
    assert ((monotonic_ns() - start) / 1e9) < 0.05
    assert output_value == {"a": 0}


def test_pydantic_model():
    def example_function():
        x = 5
        y = 10
        a = x + y + calculate_primes(10000)
        b = x + calculate_primes(1000000)
        return ExampleResponse(a=a, b=b)

    optimized_func = crop_function_for_return_keys(example_function, ["a"], locals())

    start = monotonic_ns()
    output_value = optimized_func()
    assert ((monotonic_ns() - start) / 1e9) < 0.05
    assert output_value == {"a": 1244}


@pytest.mark.asyncio
async def test_async_function():
    async def example_fn_short():
        await asyncio.sleep(0.001)
        return 5

    async def example_fn_long():
        await asyncio.sleep(10)
        return 10

    async def example_function_async():
        x = 5
        y = 10
        a = x + y + await example_fn_short()
        b = x + await example_fn_long()
        return ExampleResponse(a=a, b=b)

    optimized_func_async = crop_function_for_return_keys(
        example_function_async, ["a"], locals()
    )

    start = monotonic_ns()
    output_value = await optimized_func_async()
    assert ((monotonic_ns() - start) / 1e9) < 0.05
    assert output_value == {"a": 20}


def test_invalid_return_type():
    def example_function():
        return 5

    with pytest.raises(FunctionCropException):
        crop_function_for_return_keys(example_function, ["a"], locals())


class _Viewer:
    def __init__(self, is_admin: bool):
        self.is_admin = is_admin


def _load_viewer(is_admin: bool) -> _Viewer:
    return _Viewer(is_admin)


class _ViewerScope:
    def __init__(self, is_admin: bool):
        self.is_admin = is_admin

    def __enter__(self):
        if not self.is_admin:
            raise PermissionError("Forbidden")
        return self

    def __exit__(self, *args):
        return False


def _guard_with_raise(is_admin: bool):
    viewer = _load_viewer(is_admin)
    if not viewer.is_admin:
        raise PermissionError("Forbidden")
    a = calculate_primes(10)
    b = calculate_primes(1000000)
    return {"a": a, "b": b}


def _guard_with_nested_raise(is_admin: bool):
    viewer = _load_viewer(is_admin)
    if viewer:
        if not viewer.is_admin:
            raise PermissionError("Forbidden")
    a = calculate_primes(10)
    b = calculate_primes(1000000)
    return {"a": a, "b": b}


def _guard_with_assert(is_admin: bool):
    viewer = _load_viewer(is_admin)
    assert viewer.is_admin, "Forbidden"
    a = calculate_primes(10)
    b = calculate_primes(1000000)
    return {"a": a, "b": b}


def _guard_with_try(is_admin: bool):
    viewer = _load_viewer(is_admin)
    try:
        assert viewer.is_admin
    except AssertionError:
        raise PermissionError("Forbidden")
    a = calculate_primes(10)
    b = calculate_primes(1000000)
    return {"a": a, "b": b}


def _guard_with_context_manager(is_admin: bool):
    with _ViewerScope(is_admin):
        a = calculate_primes(10)
    b = calculate_primes(1000000)
    return {"a": a, "b": b}


def _guard_with_loop(is_admin: bool):
    viewers = [_load_viewer(is_admin)]
    for viewer in viewers:
        if not viewer.is_admin:
            raise PermissionError("Forbidden")
    a = calculate_primes(10)
    b = calculate_primes(1000000)
    return {"a": a, "b": b}


def _guard_with_call(is_admin: bool):
    _ViewerScope(is_admin).__enter__()
    a = calculate_primes(10)
    b = calculate_primes(1000000)
    return {"a": a, "b": b}


@pytest.mark.parametrize(
    "guarded_function",
    [
        _guard_with_raise,
        _guard_with_nested_raise,
        _guard_with_assert,
        _guard_with_try,
        _guard_with_context_manager,
        _guard_with_loop,
        _guard_with_call,
    ],
)
def test_cropped_function_keeps_guards(guarded_function):
    """
    Logic that can stop the function before it returns has to survive the crop, along
    with everything that it reads. We still skip the unrelated expensive work.

    """
    optimized_func = crop_function_for_return_keys(guarded_function, ["a"])

    with pytest.raises((PermissionError, AssertionError)):
        optimized_func(False)

    start = monotonic_ns()
    assert optimized_func(True) == {"a": 4}
    assert ((monotonic_ns() - start) / 1e9) < 0.05


def _require_admin(is_admin: bool) -> _Viewer:
    if not is_admin:
        raise PermissionError("Forbidden")
    return _Viewer(is_admin)


def _guard_assigned_unused(is_admin: bool):
    _viewer = _require_admin(is_admin)
    a = calculate_primes(10)
    b = calculate_primes(1000000)
    return {"a": a, "b": b}


def _guard_assigned_annotated(is_admin: bool):
    viewer: _Viewer = _require_admin(is_admin)
    a = calculate_primes(10)
    b = calculate_primes(1000000)
    return {"a": a, "b": b, "viewer": viewer.is_admin}


def _guard_assigned_for_other_key(is_admin: bool):
    viewer = _require_admin(is_admin)
    label = str(viewer.is_admin)
    a = calculate_primes(10)
    b = calculate_primes(1000000)
    return {"a": a, "b": b, "label": label}


def _guard_assigned_converted_for_other_key(is_admin: bool):
    viewer = _require_admin(is_admin)
    a = calculate_primes(10)
    b = calculate_primes(1000000)
    return {"a": a, "b": b, "viewer": repr(viewer)}


def _guard_assigned_in_branch(is_admin: bool):
    if True:
        _viewer = _require_admin(is_admin)
        b = calculate_primes(1000000)
    a = calculate_primes(10)
    return {"a": a, "b": b}


def _guard_in_condition(is_admin: bool):
    b = 0
    if _require_admin(is_admin):
        b = calculate_primes(1000000)
    a = calculate_primes(10)
    return {"a": a, "b": b}


def _guard_in_walrus(is_admin: bool):
    b = calculate_primes(1000000 if (viewer := _require_admin(is_admin)) else 0)
    a = calculate_primes(10)
    return {"a": a, "b": b, "viewer": viewer.is_admin}


def _guard_chained_assignment(is_admin: bool):
    b = _viewer = _require_admin(is_admin)
    a = calculate_primes(10)
    return {"a": a, "b": b}


def _guard_subscript(is_admin: bool):
    _allowed = {True: "ok"}[is_admin]
    a = calculate_primes(10)
    b = calculate_primes(1000000)
    return {"a": a, "b": b}


@pytest.mark.parametrize(
    "guarded_function,skips_b",
    [
        (_guard_assigned_unused, True),
        (_guard_assigned_annotated, True),
        (_guard_assigned_for_other_key, True),
        (_guard_assigned_converted_for_other_key, True),
        (_guard_assigned_in_branch, True),
        (_guard_in_condition, True),
        # The guard is part of the expensive statement, so that has to run too
        (_guard_in_walrus, False),
        (_guard_chained_assignment, True),
        (_guard_subscript, True),
    ],
)
def test_cropped_function_keeps_assigned_guards(guarded_function, skips_b: bool):
    """
    A permission check that returns a value is often written as an assignment, whose
    variable may have nothing to do with the requested keys.

    """
    optimized_func = crop_function_for_return_keys(guarded_function, ["a"])

    with pytest.raises((PermissionError, KeyError)):
        optimized_func(False)

    start = monotonic_ns()
    assert optimized_func(True) == {"a": 4}
    if skips_b:
        assert ((monotonic_ns() - start) / 1e9) < 0.05


MAINTENANCE_MODE = False


def _reads_module_flag():
    if MAINTENANCE_MODE:
        raise PermissionError("Down for maintenance")
    return {"a": 1, "b": 2}


def test_cropped_function_reads_live_globals(monkeypatch: pytest.MonkeyPatch):
    """
    Cropped functions are cached, so they can't hold on to the module's variables as
    they were at the time of the crop.

    """
    original = _reads_module_flag
    optimized_func = crop_function_for_return_keys(original, ["a"])
    assert optimized_func() == {"a": 1}
    # Compiling the cropped function doesn't replace the original
    assert _reads_module_flag is original

    monkeypatch.setitem(globals(), "MAINTENANCE_MODE", True)
    with pytest.raises(PermissionError):
        optimized_func()


def test_cropped_function_keeps_indirect_inputs():
    """
    Values that reach the output through keyword arguments, attribute access or
    in-place updates are still inputs of that output.

    """

    def combine(*, left: int, right: int) -> int:
        return left + right

    def example_function(factor: int):
        base = _load_viewer(True)
        x = 5 * factor
        y: int = 10
        y += 1
        totals = {"count": 0}
        totals["count"] += x
        a = combine(left=totals["count"], right=y) + int(base.is_admin)
        b = calculate_primes(1000000)
        return {"a": a, "b": b}

    optimized_func = crop_function_for_return_keys(example_function, ["a"], locals())

    start = monotonic_ns()
    assert optimized_func(2) == {"a": 22}
    assert ((monotonic_ns() - start) / 1e9) < 0.05


def _early_return(is_admin: bool):
    if not is_admin:
        return {"a": 0, "b": 0}
    return {"a": 1, "b": 2}


def _spread_return(is_admin: bool):
    values = {"a": 1}
    return {**values, "b": 2}


def _implicit_key(is_admin: bool):
    return ExampleResponse(b=2, **{"a": 1})


def _generator(is_admin: bool):
    yield 1
    return {"a": 1, "b": 2}


def _dynamic_scope(is_admin: bool):
    a = 1
    b = 2
    return {"a": locals()["a"], "b": b}


def _closure_function():
    secret = 5

    def example_function(is_admin: bool):
        return {"a": secret, "b": 2}

    return example_function


@pytest.mark.parametrize(
    "uncroppable_function",
    [
        _early_return,
        _spread_return,
        _implicit_key,
        _generator,
        _dynamic_scope,
        _closure_function(),
    ],
)
def test_uncroppable_functions_are_refused(uncroppable_function):
    """
    When we can't be sure that a cropped function behaves like the original for the
    requested keys, we refuse to crop it so callers can use the original instead.

    """
    with pytest.raises(FunctionCropException):
        crop_function_for_return_keys(uncroppable_function, ["a"])
