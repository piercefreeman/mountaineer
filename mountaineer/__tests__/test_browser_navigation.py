"""
Browser tests for client navigation, run against the same app twice: once
from a production build and once through the development server.

The app lives in fixtures/browser_app. Each test loads it in Chromium and
checks behavior a user would see, so a regression in either the build
pipeline or the dev server shows up here even when the router's own unit
tests (test_client_router.py) still pass.

"""

import json
import os
import subprocess
import sys
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from shutil import copytree, ignore_patterns
from time import sleep, time

import httpx
import pytest
from playwright.sync_api import (
    Browser,
    ConsoleMessage,
    Page,
    Route,
    sync_playwright,
)

from mountaineer.__tests__.fixtures import get_fixture_path
from mountaineer.io import get_free_port

pytestmark = pytest.mark.integration_tests

PACKAGE = "browser_app"
WEBCONTROLLER = f"{PACKAGE}.app:controller"

# A document-level marker: it survives client navigation and disappears
# when the browser loads a new document.
MARK_DOCUMENT = "window.__sameDocument = true"
SAME_DOCUMENT = "window.__sameDocument === true"


@dataclass
class RunningApp:
    mode: str
    base_url: str
    log_path: Path

    def url(self, path: str) -> str:
        return f"{self.base_url}{path}"


@dataclass
class BrowserPage:
    page: Page
    errors: list[str] = field(default_factory=list)

    def goto(self, url: str) -> None:
        self.page.goto(url)
        wait_for_hydration(self.page)

    def assert_no_errors(self, allow: str | None = None) -> None:
        unexpected = [
            error for error in self.errors if allow is None or allow not in error
        ]
        assert unexpected == []


@pytest.fixture(scope="module")
def browser_project(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("browser_project")
    copytree(
        get_fixture_path(PACKAGE),
        root,
        dirs_exist_ok=True,
        ignore=ignore_patterns("node_modules", ".mountaineer", "__pycache__"),
    )
    _run(
        ["npm", "ci", "--no-fund", "--no-audit"],
        cwd=root / PACKAGE / "views",
    )
    return root


@pytest.fixture(scope="module", params=["production", "development"])
def running_app(
    request: pytest.FixtureRequest,
    browser_project: Path,
    browser: Browser,
) -> Iterator[RunningApp]:
    mode = request.param
    port = get_free_port()
    env = dict(
        os.environ,
        PYTHONPATH=os.pathsep.join(
            [str(browser_project), os.environ.get("PYTHONPATH", "")]
        ),
        ENVIRONMENT=mode,
    )

    if mode == "production":
        _run(
            [
                sys.executable,
                "-c",
                "from mountaineer.cli import handle_build; "
                f"handle_build(webcontroller={WEBCONTROLLER!r})",
            ],
            cwd=browser_project,
            env=env,
        )
        command = [
            sys.executable,
            "-m",
            "uvicorn",
            f"{PACKAGE}.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ]
    else:
        command = [
            sys.executable,
            "-c",
            "from mountaineer.cli import handle_runserver; "
            f"handle_runserver(package={PACKAGE!r}, "
            f"webservice={PACKAGE + '.main:app'!r}, "
            f"webcontroller={WEBCONTROLLER!r}, host='127.0.0.1', port={port})",
        ]

    log_path = browser_project / f"{mode}-server.log"
    with log_path.open("w") as log:
        process = subprocess.Popen(
            command,
            cwd=browser_project,
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    app = RunningApp(mode=mode, base_url=f"http://127.0.0.1:{port}", log_path=log_path)
    try:
        _wait_for_server(app, process)
        # The dev server optimizes dependencies on first use and may reload
        # the page once when it does. Load every page here so that happens
        # before the tests start counting documents.
        warmup = browser.new_page()
        for path in ("/", "/items/1"):
            warmup.goto(app.url(path))
            wait_for_hydration(warmup)
            warmup.wait_for_load_state("networkidle")
        warmup.close()
        yield app
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()


@pytest.fixture(scope="module")
def browser() -> Iterator[Browser]:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        yield browser
        browser.close()


@pytest.fixture
def browser_page(browser: Browser) -> Iterator[BrowserPage]:
    context = browser.new_context()
    page = context.new_page()
    wrapped = BrowserPage(page=page)

    def on_console(message: ConsoleMessage) -> None:
        if message.type == "error":
            wrapped.errors.append(message.text)

    page.on("console", on_console)
    page.on("pageerror", lambda error: wrapped.errors.append(str(error)))
    yield wrapped
    context.close()


def wait_for_hydration(page: Page) -> None:
    page.wait_for_function("document.documentElement.dataset.hydrated === 'true'")


def test_server_html_renders_use_client_and_keeps_client_only_off(
    running_app: RunningApp,
):
    # React separates adjacent text with <!-- --> in server HTML.
    html = httpx.get(running_app.url("/")).text.replace("<!-- -->", "")
    assert "home hello" in html
    # "use client" components render on the server.
    assert "count:0" in html
    # clientOnly() renders its fallback on the server, never the module.
    assert "loading browser-only" in html
    assert "browser-only:" not in html


def test_page_hydrates_and_runs_client_components(
    running_app: RunningApp, browser_page: BrowserPage
):
    page = browser_page.page
    browser_page.goto(running_app.url("/"))

    page.click("#counter")
    page.wait_for_selector("#counter:has-text('count:1')")
    page.wait_for_selector("#browser-only:has-text('browser-only:measured')")
    browser_page.assert_no_errors()


def test_link_clicks_keep_layouts_mounted(
    running_app: RunningApp, browser_page: BrowserPage
):
    page = browser_page.page
    browser_page.goto(running_app.url("/"))
    page.evaluate(MARK_DOCUMENT)
    page.fill("#layout-note", "kept")

    page.click("#nav-item-1")
    page.wait_for_selector("#item-title:has-text('Item 1')")
    assert page.evaluate(SAME_DOCUMENT)
    assert page.title() == "Item 1"
    assert page.input_value("#layout-note") == "kept"
    assert page.text_content("#location") == "/items/1"
    assert page.text_content("#pending") == "false"

    # Between pages under the same nested layout, that layout stays mounted.
    page.fill("#items-filter", "also kept")
    page.click("#nav-item-2")
    page.wait_for_selector("#item-title:has-text('Item 2')")
    assert page.input_value("#items-filter") == "also kept"
    assert page.evaluate("window.itemsLayoutMounts") == 1

    page.go_back()
    page.wait_for_selector("#item-title:has-text('Item 1')")
    assert page.evaluate(SAME_DOCUMENT)
    assert page.input_value("#layout-note") == "kept"
    browser_page.assert_no_errors()


def test_component_css_applies_after_client_navigation(
    running_app: RunningApp, browser_page: BrowserPage
):
    page = browser_page.page
    browser_page.goto(running_app.url("/"))
    page.evaluate(MARK_DOCUMENT)

    page.click("#nav-item-1")
    page.wait_for_selector("#item-title:has-text('Item 1')")
    assert page.evaluate(SAME_DOCUMENT)
    page.wait_for_function(
        "getComputedStyle(document.getElementById('item-title')).color"
        " === 'rgb(12, 34, 56)'"
    )
    browser_page.assert_no_errors()


def test_reload_links_and_navigate_reload_load_new_documents(
    running_app: RunningApp, browser_page: BrowserPage
):
    page = browser_page.page
    browser_page.goto(running_app.url("/"))

    page.evaluate(MARK_DOCUMENT)
    page.click("#reload-item-2")
    page.wait_for_url("**/items/2")
    wait_for_hydration(page)
    assert not page.evaluate(SAME_DOCUMENT)

    # data-mountaineer-reload="false" hands the link back to the router.
    page.evaluate(MARK_DOCUMENT)
    page.click("#routed-item-3")
    page.wait_for_selector("#item-title:has-text('Item 3')")
    assert page.evaluate(SAME_DOCUMENT)

    page.click("#navigate-reload")
    page.wait_for_url("**/items/4")
    wait_for_hydration(page)
    page.wait_for_selector("#item-title:has-text('Item 4')")
    assert not page.evaluate(SAME_DOCUMENT)
    browser_page.assert_no_errors()


def test_error_tsx_replaces_only_the_failing_page(
    running_app: RunningApp, browser_page: BrowserPage
):
    page = browser_page.page
    browser_page.goto(running_app.url("/items/1"))
    page.evaluate(MARK_DOCUMENT)
    page.fill("#items-filter", "kept")

    page.click("#break")
    page.wait_for_selector("#item-error-message:has-text('item 1 broke')")
    assert page.query_selector("#item-title") is None
    # The layouts above error.tsx keep rendering, with their state.
    assert page.input_value("#items-filter") == "kept"
    assert page.text_content("#app-name") == "Browser fixture"

    page.click("#error-reset")
    page.wait_for_selector("#item-title:has-text('Item 1')")

    page.click("#break")
    page.wait_for_selector("#item-error")
    with page.expect_request(lambda request: "/items/1" in request.url):
        page.click("#error-retry")
    page.wait_for_selector("#item-title:has-text('Item 1')")
    assert page.evaluate(SAME_DOCUMENT)

    # Moving to another page under the same error.tsx clears the error.
    page.click("#break")
    page.wait_for_selector("#item-error")
    page.click("#nav-item-2")
    page.wait_for_selector("#item-title:has-text('Item 2')")
    assert page.evaluate(SAME_DOCUMENT)
    browser_page.assert_no_errors(allow="broke")


def test_navigate_refuses_urls_that_would_run_script(
    running_app: RunningApp, browser_page: BrowserPage
):
    page = browser_page.page
    browser_page.goto(running_app.url("/"))
    page.evaluate(MARK_DOCUMENT)

    for url in ("javascript:window.__ran = true", "data:text/html,<p>x</p>"):
        for options in ("{}", "{ reload: true }"):
            outcome = page.evaluate(
                f"window.__MOUNTAINEER_ROUTER__.navigate({json.dumps(url)}, {options})"
                ".then(() => 'followed', (error) => error.message)"
            )
            assert "only follows http and https" in outcome

    page.wait_for_timeout(200)
    assert page.evaluate("window.__ran") is None
    assert page.evaluate(SAME_DOCUMENT)
    assert page.url == running_app.url("/")
    browser_page.assert_no_errors()


def test_bundles_from_other_origins_are_never_imported(
    running_app: RunningApp, browser_page: BrowserPage
):
    page = browser_page.page
    foreign_bundle = "https://cdn.example.test/bundle.js"
    foreign_requests: list[str] = []
    page.on(
        "request",
        lambda request: (
            foreign_requests.append(request.url)
            if request.url.startswith("https://cdn.example.test/")
            else None
        ),
    )
    page.route(
        "https://cdn.example.test/**",
        lambda route: route.fulfill(
            content_type="text/javascript",
            headers={"Access-Control-Allow-Origin": "*"},
            body="window.__foreignBundleRan = true; export const components = [];",
        ),
    )

    def tampered_navigation(route: Route) -> None:
        # A navigation payload that points at someone else's script.
        if route.request.headers.get("x-mountaineer-navigate") != "1":
            route.continue_()
            return
        route.fulfill(
            content_type="application/json",
            headers={"X-Mountaineer-Navigate": "1"},
            body=json.dumps(
                {
                    "head": "<title>Item 2</title>",
                    "server_data": {},
                    "client_imports": [foreign_bundle],
                }
            ),
        )

    page.route("**/items/2", tampered_navigation)
    browser_page.goto(running_app.url("/"))
    page.evaluate(MARK_DOCUMENT)

    page.click("#nav-item-2")
    page.wait_for_url("**/items/2")
    wait_for_hydration(page)
    page.wait_for_selector("#item-title:has-text('Item 2')")
    # The router left the page to the browser instead of running the script.
    assert not page.evaluate(SAME_DOCUMENT)
    assert foreign_requests == []
    browser_page.assert_no_errors()


def _run(command: list[str], cwd: Path, env: dict[str, str] | None = None) -> None:
    result = subprocess.run(command, cwd=cwd, env=env, capture_output=True, text=True)
    assert result.returncode == 0, (
        f"{' '.join(command)} failed\n"
        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )


def _wait_for_server(app: RunningApp, process: subprocess.Popen, timeout=60) -> None:
    deadline = time() + timeout
    while time() < deadline:
        if process.poll() is not None:
            pytest.fail(f"{app.mode} server exited:\n{app.log_path.read_text()}")
        try:
            if httpx.get(app.url("/")).status_code == 200:
                return
        except httpx.HTTPError:
            pass
        sleep(0.2)
    pytest.fail(f"{app.mode} server didn't start:\n{app.log_path.read_text()}")
