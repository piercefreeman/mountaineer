"""
Collection of utilities to "crop" python functions to only execute a sub-AST worth
of logic that's required to produce the output value.

"""

import ast
import inspect
from textwrap import dedent
from types import FunctionType, MethodType
from typing import Any, Iterator, cast

from pydantic import BaseModel

from mountaineer.logging import LOGGER

# Builtins that read or write local variables by name. We can't follow which
# variables these touch, so their presence rules out cropping.
DYNAMIC_SCOPE_BUILTINS = {"locals", "vars", "eval", "exec"}


class FunctionCropException(Exception):
    """
    Raised when a function can't be cropped while being sure that the result still
    behaves like the original for the requested keys. Callers should run the original
    function instead.

    """

    pass


def crop_function_for_return_keys(
    func: FunctionType | MethodType,
    keys: list[str],
    locals: dict[str, Any] | None = None,
):
    """
    Performs static analysis on the given function. Expects this function to either return
    a dictionary or a BaseModel.

    Returns a new synthetic function that always returns a dictionary, just with the subset
    of keys that are specified. Will only perform the computation necessary to directly calculate
    these keys, which saves compute for other non-required functions.

    The only statements that are removed are plain variable assignments (and `if` blocks
    made up of them) whose values don't feed into the requested keys. We assume the
    right-hand side of such an assignment has no side effects that the rest of the function
    relies on. Everything else is kept as written, together with the variables that it reads:
    raise, assert, try, with, loops, bare function calls, attribute and item assignments, etc.
    This guarantees that logic which stops the function early (like permission checks) runs
    the same as in the original.

    Known limitations, which raise a FunctionCropException:
        - Only one "return" statement is supported, as the last statement of the function.
            If you have conditional logic that returns different response payloads, this
            cropping will not work. Instead, have one return payload with multiple
            conditional input variables.
        - The return has to spell out each requested key, as a dictionary literal, dict()
            or a pydantic model constructed with keyword arguments.
        - The function can't rely on variables from an enclosing function scope, which
            includes the zero-argument form of super().

    :raises FunctionCropException: If the function can't be cropped safely.

    """
    function = cast(
        FunctionType,
        func.__func__ if inspect.ismethod(func) else func,
    )

    isolated_namespace = function.__globals__.copy()
    if locals:
        isolated_namespace.update(locals)

    # The cropped function is rebuilt at the module level, so it loses access to
    # any enclosing function scopes of the original
    unwrapped_function = inspect.unwrap(function)
    missing_closure_vars = [
        name
        for name in getattr(unwrapped_function, "__code__").co_freevars
        if name not in (locals or {})
    ]
    if missing_closure_vars:
        raise FunctionCropException(
            f"it relies on variables from an enclosing scope ({', '.join(missing_closure_vars)})"
        )

    try:
        source = inspect.getsource(function)
        tree = ast.parse(dedent(source))
    except (OSError, TypeError, SyntaxError) as e:
        raise FunctionCropException(f"its source code can't be parsed ({e})") from e

    function_def = tree.body[0] if tree.body else None
    if not isinstance(function_def, (ast.FunctionDef, ast.AsyncFunctionDef)):
        raise FunctionCropException("it isn't defined with a def statement")

    known_pydantic_models = [
        model_name
        for model_name, model in isolated_namespace.items()
        if inspect.isclass(model) and issubclass(model, BaseModel)
    ]

    validate_function_is_croppable(function_def)
    return_values = parse_return_values(function_def, known_pydantic_models)

    missing_keys = [key for key in keys if key not in return_values]
    if missing_keys:
        raise FunctionCropException(
            f"its return statement doesn't explicitly set {', '.join(missing_keys)}"
        )

    # Everything that the requested values read, directly or through the statements
    # that we have to keep
    body = function_def.body[:-1]
    needed_vars: set[str] = set()
    for key in keys:
        needed_vars |= get_referenced_names(return_values[key])
    needed_vars = resolve_needed_vars(body, needed_vars)

    LOGGER.debug(f"Variables needed to crop {function.__name__}: {needed_vars}")

    function_def.body = [
        *reduce_statements(body, needed_vars),
        ast.Return(
            value=ast.Dict(
                keys=[ast.Constant(value=key) for key in keys],
                values=[return_values[key] for key in keys],
            )
        ),
    ]

    # Fix line numbers and compile
    try:
        optimized_tree = ast.fix_missing_locations(tree)
        code = compile(optimized_tree, filename="<ast>", mode="exec")
        exec(code, isolated_namespace)
    except Exception as e:
        raise FunctionCropException(
            f"the cropped function couldn't be rebuilt ({type(e).__name__}: {e})"
        ) from e

    return isolated_namespace[function.__name__]


def iter_function_scope(node: ast.AST) -> Iterator[ast.AST]:
    """
    Walk the nodes that execute as part of this function, without descending into
    the bodies of nested functions, lambdas or classes.

    """
    for child in ast.iter_child_nodes(node):
        yield child
        if not isinstance(
            child,
            (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef),
        ):
            yield from iter_function_scope(child)


def validate_function_is_croppable(
    function_def: ast.FunctionDef | ast.AsyncFunctionDef,
):
    """
    Refuse the functions whose control flow or variable access we can't follow with
    a static read of their body.

    """
    scope_nodes = list(iter_function_scope(function_def))

    returns = [node for node in scope_nodes if isinstance(node, ast.Return)]
    if len(returns) != 1 or function_def.body[-1] is not returns[0]:
        raise FunctionCropException(
            "it needs exactly one return, as the last statement of the function"
        )

    for node in scope_nodes:
        if isinstance(node, (ast.Yield, ast.YieldFrom)):
            raise FunctionCropException("it is a generator")
        if isinstance(node, (ast.Global, ast.Nonlocal)):
            raise FunctionCropException("it declares global or nonlocal variables")

    # Unlike the checks above, also consider nested functions here since they can read
    # the variables of our function
    for node in ast.walk(function_def):
        if isinstance(node, ast.Name) and node.id in DYNAMIC_SCOPE_BUILTINS:
            raise FunctionCropException(f"it accesses variables through {node.id}()")


def parse_return_values(
    function_def: ast.FunctionDef | ast.AsyncFunctionDef,
    known_pydantic_models: list[str],
) -> dict[str, ast.expr]:
    """
    Map each key of the returned payload to the expression that calculates it. Supports
    dictionary literals, dict() and pydantic models built with keyword arguments.

    """
    return_stmt = function_def.body[-1]
    if not isinstance(return_stmt, ast.Return):
        raise FunctionCropException("it doesn't end with a return statement")

    value = return_stmt.value
    return_values: dict[str, ast.expr] = {}

    if isinstance(value, ast.Dict):
        for key, key_value in zip(value.keys, value.values):
            if not (isinstance(key, ast.Constant) and isinstance(key.value, str)):
                raise FunctionCropException(
                    "its returned dictionary has keys that aren't string literals"
                )
            return_values[key.value] = key_value
    elif (
        isinstance(value, ast.Call)
        and isinstance(value.func, ast.Name)
        and (value.func.id == "dict" or value.func.id in known_pydantic_models)
    ):
        if value.args or any(keyword.arg is None for keyword in value.keywords):
            raise FunctionCropException(
                "its return value isn't built from keyword arguments alone"
            )
        for keyword in value.keywords:
            return_values[cast(str, keyword.arg)] = keyword.value
    else:
        raise FunctionCropException(
            "it has an unknown return type, expected a dictionary or a pydantic model"
        )

    return return_values


def get_referenced_names(node: ast.AST) -> set[str]:
    """
    All variable names that appear anywhere within this node, whether they're read,
    assigned or deleted.

    """
    return {child.id for child in ast.walk(node) if isinstance(child, ast.Name)}


def get_assigned_names(node: ast.AST) -> set[str]:
    return {
        child.id
        for child in ast.walk(node)
        if isinstance(child, ast.Name) and isinstance(child.ctx, ast.Store)
    }


def is_variable_target(target: ast.expr) -> bool:
    """
    Whether an assignment target only binds local variables, like `a` or `a, *b`.
    Targets that write into an existing object (`self.a`, `values["a"]`) don't count.

    """
    if isinstance(target, ast.Name):
        return True
    if isinstance(target, ast.Starred):
        return is_variable_target(target.value)
    if isinstance(target, (ast.Tuple, ast.List)):
        return all(is_variable_target(element) for element in target.elts)
    return False


def is_removable(stmt: ast.stmt, needed_vars: set[str]) -> bool:
    """
    Whether a statement can be dropped without changing the requested values. This is
    intentionally an allowlist: statements that we don't explicitly know to be safe
    are always kept.

    """
    if isinstance(stmt, ast.Pass):
        return True

    if isinstance(stmt, ast.Assign):
        return all(
            is_variable_target(target) for target in stmt.targets
        ) and not get_assigned_names(stmt).intersection(needed_vars)

    if isinstance(stmt, ast.AnnAssign):
        return is_variable_target(stmt.target) and not get_assigned_names(
            stmt
        ).intersection(needed_vars)

    if isinstance(stmt, ast.If):
        # The condition itself can bind variables through the walrus operator
        return not get_assigned_names(stmt.test).intersection(needed_vars) and all(
            is_removable(child, needed_vars) for child in stmt.body + stmt.orelse
        )

    return False


def resolve_needed_vars(body: list[ast.stmt], needed_vars: set[str]) -> set[str]:
    """
    Expand the needed variables with everything that is referenced by the statements
    that we keep. Keeping more statements can in turn make more variables needed, so
    this repeats until it settles.

    """
    needed_vars = set(needed_vars)

    def collect(stmts: list[ast.stmt]):
        for stmt in stmts:
            if is_removable(stmt, needed_vars):
                continue
            if isinstance(stmt, ast.If):
                needed_vars.update(get_referenced_names(stmt.test))
                collect(stmt.body)
                collect(stmt.orelse)
            else:
                needed_vars.update(get_referenced_names(stmt))

    while True:
        previous_count = len(needed_vars)
        collect(body)
        if len(needed_vars) == previous_count:
            return needed_vars


def reduce_statements(stmts: list[ast.stmt], needed_vars: set[str]) -> list[ast.stmt]:
    """
    Drop the removable statements. Only `if` blocks are reduced from the inside, every
    other kept statement stays exactly as it was written.

    """
    reduced: list[ast.stmt] = []
    for stmt in stmts:
        if is_removable(stmt, needed_vars):
            continue
        if isinstance(stmt, ast.If):
            # An if block needs a body, even when only its else branch is kept
            reduced_body = reduce_statements(stmt.body, needed_vars)
            stmt.body = reduced_body if reduced_body else [ast.Pass()]
            stmt.orelse = reduce_statements(stmt.orelse, needed_vars)
        reduced.append(stmt)
    return reduced
