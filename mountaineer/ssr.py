import logging
import os
from asyncio import get_running_loop
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from functools import cache
from json import dumps as json_dumps
from os import cpu_count as os_cpu_count, environ
from re import finditer as re_finditer
from threading import Lock
from typing import Any, cast

from mountaineer import mountaineer as mountaineer_rs  # type: ignore
from mountaineer.logging import debug_artifacts_enabled, debug_log_artifact
from mountaineer.source_maps import SourceMapParser
from mountaineer.static import get_static_path


class V8RuntimeError(Exception):
    """
    An exception thrown by the V8 runtime in the case of a permanent failure that
    involves the content of the script.

    Enhanced with rich context including:
    - Original raw JavaScript stack trace
    - Source-mapped stack trace (when available)
    - Code context around error locations
    - Formatted error summary
    """

    def __init__(
        self,
        message: str,
        *,
        original_stack: str | None = None,
        source_mapped_stack: str | None = None,
        code_context: dict[str, str] | None = None,
        script_content: str | None = None,
    ):
        self.original_stack = original_stack or message
        self.source_mapped_stack = source_mapped_stack
        self.code_context = code_context or {}
        self.script_content = script_content

        # Create enhanced error message
        enhanced_message = self._format_enhanced_message()
        super().__init__(enhanced_message)

    def _format_enhanced_message(self) -> str:
        """Format a comprehensive error message with all available context."""
        lines = []

        # Start with the main error message
        lines.append("JavaScript Runtime Error:")
        lines.append("=" * 50)

        # Add the primary stack trace (source-mapped if available, otherwise original)
        primary_stack = self.source_mapped_stack or self.original_stack
        lines.append(primary_stack)

        # Add code context if available
        if self.code_context:
            lines.append("\nCode Context:")
            lines.append("-" * 20)
            for location, context in self.code_context.items():
                lines.append(f"\nAt {location}:")
                lines.append(context)

        # Add additional details if we have both original and mapped stacks
        if self.source_mapped_stack and self.source_mapped_stack != self.original_stack:
            lines.append("\nOriginal Stack Trace:")
            lines.append("-" * 25)
            lines.append(self.original_stack)

        return "\n".join(lines)

    def __str__(self) -> str:
        """Return the enhanced error message."""
        return super().__str__()


def extract_code_context(script: str, line_number: int, context_lines: int = 3) -> str:
    """
    Extract lines of code around a specific line number for context.

    :param script: The full script content
    :param line_number: The line number where the error occurred (1-indexed)
    :param context_lines: Number of lines to show before and after the error line
    :return: Formatted code context string
    """
    script_lines = script.split("\n")
    total_lines = len(script_lines)

    # Validate line number bounds
    if line_number < 1 or line_number > total_lines:
        raise ValueError(
            f"Line number {line_number} is out of bounds (script has {total_lines} lines)"
        )

    # Convert to 0-indexed and ensure bounds
    error_line_idx = line_number - 1
    start_idx = max(0, error_line_idx - context_lines)
    end_idx = min(total_lines, error_line_idx + context_lines + 1)

    context_lines_list = []
    for i in range(start_idx, end_idx):
        line_num = i + 1
        line_content = script_lines[i]

        # Truncate very long lines to keep output manageable
        if len(line_content) > 120:
            line_content = line_content[:117] + "..."

        # Mark the error line with an arrow
        marker = " -> " if i == error_line_idx else "    "
        context_lines_list.append(f"{marker}{line_num:4d}: {line_content}")

    # Add a header showing the location if we're deep in a large file
    if line_number > 50:
        header = (
            f"Context around line {line_number} (script has {total_lines} total lines):"
        )
        return header + "\n" + "\n".join(context_lines_list)

    return "\n".join(context_lines_list)


def extract_error_locations_from_stack(stack_trace: str) -> list[tuple[str, int, int]]:
    """
    Extract file, line, and column information from a JavaScript stack trace.

    :param stack_trace: The JavaScript stack trace string
    :return: List of tuples containing (file, line, column)
    """
    locations = []

    # Single comprehensive regex that handles both formats:
    # - "at Object.x (<anonymous>:19:19)" (with function names)
    # - "at <anonymous>:10944:8" (without function names)
    pattern = r"at (?:.+? \()?([^:)]+):(\d+):(\d+)\)?"

    for match in re_finditer(pattern, stack_trace):
        file_name = match.group(1)
        line_number = int(match.group(2))
        column_number = int(match.group(3))
        locations.append((file_name, line_number, column_number))

    return locations


def fix_exception_lines(*, exception: str, injected_script: str):
    """
    Since we create a synthetic script to run in the V8 runtime, the line numbers
    of the in-application stack trace will be offset by however long our
    injected script is. This function re-processed the stack trace to fix the
    line number.

    """
    offset_lines = injected_script.count("\n")
    logging.debug(f"Fixing exception lines with offset: {offset_lines}")

    text_replacements: dict[tuple[int, int], str] = {}

    # Handle both stack trace formats with a comprehensive regex
    # Matches: "(<anonymous>:12345:67)" or "at <anonymous>:12345:67"
    for match in re_finditer(r"(at (?:.+? \()?|\()([^:)]+):(\d+):(\d+)\)?", exception):
        line_number = int(match.group(3))
        corrected_line = line_number - offset_lines

        # Only replace the line numbers, and only if they're positive after correction
        if corrected_line > 0:
            text_replacements[match.span(3)] = str(corrected_line)
            logging.debug(f"Correcting line {line_number} -> {corrected_line}")
        else:
            logging.warning(
                f"Line number {line_number} would become {corrected_line} after correction, skipping"
            )

    sorted_replacements = sorted(
        text_replacements.items(), key=lambda x: x[0][0], reverse=True
    )

    for (start, end), replacement in sorted_replacements:
        exception = exception[:start] + replacement + exception[end:]

    logging.debug(f"Fixed exception: {exception}")
    return exception


class _RenderCache:
    """
    LRU cache of rendered HTML keyed by (bundle, SERVER_DATA json).

    The bundle string is part of the key directly. Python caches a str's hash on
    the object and compares identical objects by identity, so lookups for the
    long-lived bundle strings held by each controller stay O(len(data_json)).
    Shared across render threads, so mutations happen under a lock.

    """

    def __init__(self, maxsize: int, max_item_bytes: int):
        self.maxsize = maxsize
        self.max_item_bytes = max_item_bytes
        self.entries: OrderedDict[tuple[str, str], str] = OrderedDict()
        self.lock = Lock()

    def get(self, key: tuple[str, str]) -> str | None:
        with self.lock:
            value = self.entries.get(key)
            if value is not None:
                self.entries.move_to_end(key)
            return value

    def put(self, key: tuple[str, str], value: str):
        if len(value) > self.max_item_bytes:
            return
        with self.lock:
            self.entries[key] = value
            self.entries.move_to_end(key)
            while len(self.entries) > self.maxsize:
                self.entries.popitem(last=False)

    def clear(self):
        with self.lock:
            self.entries.clear()


RENDER_CACHE = _RenderCache(maxsize=128, max_item_bytes=5 * 1024 * 1024)

_SSR_EXECUTOR: ThreadPoolExecutor | None = None
_SSR_EXECUTOR_LOCK = Lock()


def ssr_thread_count() -> int:
    """
    Number of threads that render SSR in parallel within one process. Each thread
    owns a long-lived V8 isolate (with its compilation cache), so memory scales
    with this value. Override with MOUNTAINEER_SSR_THREADS.

    """
    configured = environ.get("MOUNTAINEER_SSR_THREADS")
    if configured:
        return max(1, int(configured))
    return min(4, os_cpu_count() or 1)


def _get_executor() -> ThreadPoolExecutor:
    global _SSR_EXECUTOR
    if _SSR_EXECUTOR is None:
        with _SSR_EXECUTOR_LOCK:
            if _SSR_EXECUTOR is None:
                _SSR_EXECUTOR = ThreadPoolExecutor(
                    max_workers=ssr_thread_count(),
                    thread_name_prefix="mountaineer-ssr",
                )
    return _SSR_EXECUTOR


def _reset_executor_after_fork():
    # Worker threads (and their isolates) don't survive a fork
    global _SSR_EXECUTOR
    _SSR_EXECUTOR = None


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_reset_executor_after_fork)


@cache
def _polyfill_script() -> str:
    return get_static_path("ssr_polyfills.js").read_text()


def render_ssr(
    script: str,
    render_data: dict[str, Any] | str,
    hard_timeout: int | float | None = None,
    sourcemap: str | None = None,
    use_cache: bool = True,
) -> str:
    """
    Render the React component in the provided SSR javascript bundle. This file will
    be directly executed within the V8 runtime.

    Each thread reuses one V8 isolate, whose compilation cache makes re-running an
    already-seen bundle cheap, while every render still gets a fresh JavaScript context
    so no global state carries over between requests. To speed up
    requests for the same exact content (ie. same react and same data) we also cache
    the rendered HTML for a limited number of previous calls.

    :param script: The raw code of the javascript bundle to execute. Should be pre-compiled into an
        SSR compatible package with a single entrypoint.
    :param render_data: The data to inject into the SSR javascript bundle, either as a
        JSON-serializable dict or as an already-serialized JSON string
    :param hard_timeout: The maximum time to allow the render to take in seconds. If the render takes
        longer than this time, V8 will terminate the render.

    :raises TimeoutError: If the render takes longer than the hard_timeout
    :raises V8RuntimeError: If the V8 runtime throws an exception during the render

    """
    data_json = render_data if isinstance(render_data, str) else json_dumps(render_data)
    key = (script, data_json)
    if use_cache and (cached := RENDER_CACHE.get(key)) is not None:
        return cached

    result = _render_uncached(script, data_json, hard_timeout, sourcemap)
    if use_cache:
        RENDER_CACHE.put(key, result)
    return result


async def render_ssr_async(
    script: str,
    render_data: dict[str, Any] | str,
    hard_timeout: int | float | None = None,
    sourcemap: str | None = None,
) -> str:
    """
    Like render_ssr, but renders on the SSR thread pool so the event loop keeps
    serving other requests and multiple renders use multiple cores.

    """
    data_json = render_data if isinstance(render_data, str) else json_dumps(render_data)
    key = (script, data_json)
    if (cached := RENDER_CACHE.get(key)) is not None:
        return cached

    result = await get_running_loop().run_in_executor(
        _get_executor(),
        _render_uncached,
        script,
        data_json,
        hard_timeout,
        sourcemap,
    )
    RENDER_CACHE.put(key, result)
    return result


def _render_uncached(
    script: str,
    data_json: str,
    hard_timeout: int | float | None,
    sourcemap: str | None,
) -> str:
    polyfill_script = _polyfill_script()

    if debug_artifacts_enabled():
        debug_log_artifact(
            "ssr_script",
            "js",
            f"var SERVER_DATA = {data_json};\n{polyfill_script}\n{script}",
        )

    try:
        # Convert to milliseconds for the rust worker
        render_result = mountaineer_rs.render_ssr(
            script,
            int(hard_timeout * 1000) if hard_timeout else 0,
            data_json,
            polyfill_script,
        )
    except ConnectionAbortedError:
        raise TimeoutError("SSR render was interrupted after hard timeout")
    except ValueError as e:
        original_stack = str(e)
        # The bundle is compiled as its own script, so stack trace line numbers
        # already refer to the bundle as written
        js_stack = original_stack

        # Prepare enhanced error context
        source_mapped_stack = None
        code_context = {}

        # Apply source map if available
        if sourcemap:
            try:
                sourcemap_parser = SourceMapParser(script=sourcemap)
                sourcemap_parser.parse()
                source_mapped_stack = sourcemap_parser.map_exception(js_stack)
            except Exception as sourcemap_error:
                # Log but don't fail on sourcemap errors
                logging.warning(f"Failed to apply sourcemap: {sourcemap_error}")

        # Extract code context from error locations
        context_extraction_attempts = []
        try:
            # Extract context using original line numbers (before fix_exception_lines)
            original_error_locations = extract_error_locations_from_stack(
                original_stack
            )
            corrected_error_locations = extract_error_locations_from_stack(js_stack)

            context_extraction_attempts.append(
                f"Found {len(original_error_locations)} error location(s) in stack trace"
            )

            # Log debug information to help diagnose issues
            if not original_error_locations:
                logging.warning(
                    f"No error locations found in original stack: {original_stack}"
                )
                context_extraction_attempts.append(
                    "Failed to parse error locations from stack trace"
                )
            if not corrected_error_locations:
                logging.warning(
                    f"No error locations found in corrected stack: {js_stack}"
                )
                context_extraction_attempts.append(
                    "Failed to parse error locations from corrected stack trace"
                )

            for (orig_file, orig_line, orig_col), (
                corr_file,
                corr_line,
                corr_col,
            ) in zip(original_error_locations, corrected_error_locations):
                # Only extract context for anonymous locations (compiled code)
                if orig_file == "<anonymous>":
                    # Use corrected line numbers for the location key (display purposes)
                    location_key = f"<anonymous>:{corr_line}:{corr_col}"
                    # But extract context using original line numbers from full script
                    try:
                        context = extract_code_context(script, orig_line)
                        code_context[location_key] = context
                        logging.debug(
                            f"Successfully extracted context for {location_key}"
                        )
                        context_extraction_attempts.append(
                            f"Successfully extracted context for {location_key}"
                        )
                    except Exception as ctx_err:
                        logging.warning(
                            f"Failed to extract context for line {orig_line}: {ctx_err}"
                        )
                        context_extraction_attempts.append(
                            f"Failed to extract context for line {orig_line}: {str(ctx_err)}"
                        )

                    # Limit context to prevent overwhelming output
                    if len(code_context) >= 3:
                        break
                else:
                    context_extraction_attempts.append(
                        f"Skipped context extraction for {orig_file} (not anonymous)"
                    )

            if not code_context:
                logging.warning(
                    "No code context could be extracted from error locations"
                )
                context_extraction_attempts.append(
                    "No code context could be extracted from any error location"
                )

        except Exception as context_error:
            # Log but don't fail on context extraction errors
            logging.warning(
                f"Failed to extract code context: {context_error}", exc_info=True
            )
            context_extraction_attempts.append(
                f"Context extraction failed with exception: {str(context_error)}"
            )

        # Add fallback information if no context was extracted
        if not code_context and context_extraction_attempts:
            fallback_info = {
                "Context Extraction Attempted": "\n".join(
                    [
                        "Enhanced error context extraction was attempted but failed.",
                        "Extraction attempts:",
                    ]
                    + [f"  • {attempt}" for attempt in context_extraction_attempts]
                    + [
                        "",
                        "This may happen with very large scripts, unusual stack trace formats,",
                        "or when error locations point outside the script boundaries.",
                        "The basic stack trace above should still help identify the issue.",
                    ]
                )
            }
            code_context.update(fallback_info)

        raise V8RuntimeError(
            js_stack,
            original_stack=original_stack,
            source_mapped_stack=source_mapped_stack,
            code_context=code_context,
            script_content=script if len(code_context) > 0 else None,
        )

    return cast(str, render_result)
