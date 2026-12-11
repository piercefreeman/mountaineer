import asyncio
from time import monotonic_ns
from uuid import UUID, uuid4

import pytest
from pydantic import BaseModel

from mountaineer.__tests__.fixtures import get_fixture_path
from mountaineer.ssr import V8RuntimeError, render_ssr, render_ssr_async


@pytest.mark.asyncio
async def test_ssr_speed_baseline():
    all_measurements: list[float] = []

    js_contents = get_fixture_path("home_controller_ssr_with_react.js").read_text()

    class FakeModel(BaseModel):
        # We need to bust the cache
        random_id: UUID

        model_config = {
            "frozen": True,
        }

    for _ in range(50):
        start = monotonic_ns()
        await render_ssr_async(
            js_contents,
            FakeModel(random_id=uuid4()).model_dump(mode="json"),
            hard_timeout=1,
        )
        all_measurements.append((monotonic_ns() - start) / 1e9)

    assert max(all_measurements) < 0.5


# We expect an exception is raised in our thread so we don't need
# the additional log about it
@pytest.mark.asyncio
async def test_ssr_timeout():
    js_contents = get_fixture_path("complex_controller_ssr_with_react.js").read_text()

    class FakeWaitDurationModel(BaseModel):
        # Accepts this variable to determine how many ~2s intervals to spend
        # doing synthetic work
        delay_loops: int

        random_id: UUID

        model_config = {
            "frozen": True,
        }

    start = monotonic_ns()
    with pytest.raises(TimeoutError):
        await render_ssr_async(
            script=js_contents,
            render_data=FakeWaitDurationModel(
                delay_loops=5, random_id=uuid4()
            ).model_dump(mode="json"),
            hard_timeout=0.5,
        )
    assert ((monotonic_ns() - start) / 1e9) < 1.0


@pytest.mark.asyncio
async def test_ssr_exception_context():
    """
    Ensure we report the context of V8 runtime exceptions with enhanced information.
    """

    class FakeModel(BaseModel):
        random_id: UUID

        model_config = {
            "frozen": True,
        }

    js_contents = """
    var SSR = {
        x: () => {
            throw new Error('custom_error_text')
        }
    };
    """

    try:
        await render_ssr_async(
            script=js_contents,
            render_data=FakeModel(random_id=uuid4()).model_dump(mode="json"),
            hard_timeout=0,
        )
        assert False, "Expected V8RuntimeError to be raised"
    except V8RuntimeError as e:
        error_str = str(e)

        # Check that the enhanced error contains key components
        assert "JavaScript Runtime Error:" in error_str
        assert "custom_error_text" in error_str
        assert "Object.x" in error_str
        assert "<anonymous>" in error_str

        # Check that code context is included
        assert "Code Context:" in error_str
        assert "throw new Error('custom_error_text')" in error_str

        # Verify the error has the enhanced attributes
        assert hasattr(e, "original_stack")
        assert hasattr(e, "code_context")
        assert "custom_error_text" in e.original_stack
        assert len(e.code_context) > 0


@pytest.mark.asyncio
async def test_ssr_async_concurrent_renders_receive_their_own_data():
    script = "var SSR = { x: () => `<p>${SERVER_DATA.page.id}</p>` };"
    ids = [str(uuid4()) for _ in range(64)]

    rendered = await asyncio.gather(
        *[render_ssr_async(script, {"page": {"id": id}}, hard_timeout=5) for id in ids]
    )

    assert rendered == [f"<p>{id}</p>" for id in ids]


@pytest.mark.asyncio
async def test_ssr_async_recovers_after_timeout():
    script = """
    var SSR = { x: () => {
        if (SERVER_DATA.spin) { while (true) {} }
        return SERVER_DATA.value;
    } };
    """

    start = monotonic_ns()
    with pytest.raises(TimeoutError):
        await render_ssr_async(script, {"spin": True}, hard_timeout=0.2)
    assert ((monotonic_ns() - start) / 1e9) < 1.0

    rendered = await asyncio.gather(
        *[
            render_ssr_async(script, {"spin": False, "value": str(i)}, hard_timeout=5)
            for i in range(16)
        ]
    )
    assert rendered == [str(i) for i in range(16)]


def test_render_ssr_sync_is_deprecated_but_still_renders():
    with pytest.warns(DeprecationWarning, match="render_ssr_async"):
        html = render_ssr(
            "var SSR = { x: () => `<p>${SERVER_DATA.name}</p>` };",
            {"name": "sync"},
        )
    assert html == "<p>sync</p>"


@pytest.mark.asyncio
async def test_ssr_supports_queue_microtask_during_module_load():
    # Motion schedules its frame batcher this way as soon as it is imported.
    script = """
    var log = [];
    queueMicrotask(() => log.push("microtask"));
    log.push("module");
    var SSR = { x: () => log.join(",") };
    """

    rendered = await render_ssr_async(script, {}, hard_timeout=5)

    assert rendered == "module,microtask"
