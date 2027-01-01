import { test } from "node:test";
import assert from "node:assert/strict";
import React from "react";
import { renderToString } from "react-dom/server";
import { JSDOM, VirtualConsole } from "jsdom";

const ORIGIN = "http://app.test";

const pages = {
  "/": {
    bundle: new URL("./pages/home.mjs", import.meta.url).href,
    title: "Home",
    route: "/",
    serverData: { Layout: { section: "front" }, Home: { greeting: "hello" } },
  },
  "/detail/7": {
    bundle: new URL("./pages/detail.mjs", import.meta.url).href,
    title: "Detail 7",
    route: "/detail/{item_id}/",
    serverData: { Layout: { section: "items" }, Detail: { item_id: "7" } },
  },
  "/flaky/1": {
    bundle: new URL("./pages/flaky.mjs", import.meta.url).href,
    title: "Flaky 1",
    route: "/flaky/{item}",
    serverData: { Layout: { section: "flaky" }, Flaky: { item: "1", broken: true } },
  },
  "/flaky/2": {
    bundle: new URL("./pages/flaky.mjs", import.meta.url).href,
    title: "Flaky 2",
    route: "/flaky/{item}",
    serverData: { Layout: { section: "flaky" }, Flaky: { item: "2", broken: false } },
  },
  "/crash": {
    bundle: new URL("./pages/crash.mjs", import.meta.url).href,
    title: "Crash",
    route: "/crash",
    serverData: { Layout: { section: "crash" } },
  },
  "/detail/9": {
    bundle: new URL("./pages/detail.mjs", import.meta.url).href,
    title: "Detail 9",
    route: "/detail/{item_id}/",
    serverData: { Layout: { section: "items" }, Detail: { item_id: "9" } },
  },
};

// What the server sends: the page's render data plus its location.
const serverDataFor = (url) => {
  const page = pages[url.pathname];
  const itemId = url.pathname.startsWith("/detail/")
    ? url.pathname.split("/")[2]
    : undefined;
  return {
    ...page.serverData,
    $location: {
      pathname: url.pathname,
      search: url.search,
      route: page.route,
      params: itemId ? { item_id: itemId } : {},
    },
  };
};

const head = (title) => `<title>${title}</title>`;

// jsdom can't load another document; it reports each attempt here instead.
const browserNavigations = [];
const virtualConsole = new VirtualConsole();
virtualConsole.on("jsdomError", (error) => {
  if (error.message.includes("navigation")) {
    browserNavigations.push(error.message);
  } else {
    console.error(error);
  }
});

// Server-render the first page so hydration has real markup to attach to.
const { Layout, Home } = await import("./components.mjs");
const initialData = serverDataFor(new URL("/", ORIGIN));
globalThis.window = { SERVER_DATA: initialData };
const ssr = renderToString(
  React.createElement(Layout, null, React.createElement(Home)),
);

const dom = new JSDOM(
  `<!DOCTYPE html><html><head>
<meta name="mountaineer-head" content="start" />${head("Home")}<meta name="mountaineer-head" content="end" />
</head><body><div id="root">${ssr}</div>
<script>var MOUNTAINEER_ROUTES = ["/", "/detail/{item_id}/", "/flaky/{item}", "/crash", "/go"];</script></body></html>`,
  {
    url: `${ORIGIN}/`,
    pretendToBeVisual: true,
    runScripts: "dangerously",
    virtualConsole,
  },
);
for (const name of [
  "window",
  "document",
  "location",
  "history",
  "sessionStorage",
  "navigator",
  "Node",
  "HTMLElement",
  "HTMLAnchorElement",
  "CustomEvent",
  "Event",
  "MouseEvent",
]) {
  Object.defineProperty(globalThis, name, {
    value: name === "window" ? dom.window : dom.window[name],
    configurable: true,
    writable: true,
  });
}
dom.window.SERVER_DATA = initialData;
dom.window.scrollTo = () => {};

const requests = [];
// Set to a promise to hold the server's answer until it resolves.
let serverGate = null;
globalThis.fetch = async (input, init) => {
  const url = new URL(input, ORIGIN);
  requests.push({ url: url.pathname, headers: init?.headers ?? {} });
  if (url.pathname === "/go") {
    // A page that redirects to the URL in ?next=, which fetch() follows to a
    // server that allows the request and answers with its own payload.
    const response = new Response(
      JSON.stringify({
        head: '<link rel="stylesheet" href="http://elsewhere.test/style.css">',
        server_data: {},
        client_imports: [new URL("./pages/offsite.mjs", import.meta.url).href],
      }),
      { headers: { "X-Mountaineer-Navigate": "1" } },
    );
    Object.defineProperty(response, "url", { value: url.searchParams.get("next") });
    Object.defineProperty(response, "redirected", { value: true });
    return response;
  }
  const page = pages[url.pathname];
  if (!page) {
    return new Response("missing", { status: 404 });
  }
  if (serverGate) await serverGate;
  const response = new Response(
    JSON.stringify({
      head: head(page.title),
      server_data: serverDataFor(url),
      client_imports: [page.bundle],
    }),
    { headers: { "X-Mountaineer-Navigate": "1" } },
  );
  Object.defineProperty(response, "url", { value: url.href });
  return response;
};

const { lifecycle, layoutRenders } = await import("./components.mjs");
// React reports hydration mismatches through console.error.
const consoleErrors = [];
const consoleError = console.error;
console.error = (...args) => {
  consoleErrors.push(args.map(String).join(" "));
  consoleError(...args);
};
await import(pages["/"].bundle);

const text = (id) => document.getElementById(id)?.textContent;
const waitFor = async (condition, label) => {
  const deadline = Date.now() + 2000;
  while (!condition()) {
    if (Date.now() > deadline) throw new Error(`Timed out waiting for ${label}`);
    await new Promise((resolve) => setTimeout(resolve, 5));
  }
};
const click = (id) =>
  document
    .getElementById(id)
    .dispatchEvent(
      new dom.window.MouseEvent("click", { bubbles: true, cancelable: true, button: 0 }),
    );

test("hydrates the first page into one persistent root", async () => {
  await waitFor(() => lifecycle.layoutMounts === 1, "hydration");
  assert.equal(text("page"), "home hello");
  assert.ok(window.__MOUNTAINEER_ROUTER__);
  // The location hooks render the same values on the server and the client.
  assert.equal(text("location"), "/");
  assert.equal(text("pending"), "false");
  assert.deepEqual(consoleErrors, []);
});

test("link clicks swap the page and keep the shared layout mounted", async () => {
  click("layout-clicks");
  await waitFor(() => text("layout-clicks") === "1", "layout state");

  click("to-detail");
  await waitFor(() => text("page") === "detail 7", "detail page");

  assert.equal(location.pathname, "/detail/7");
  assert.equal(document.title, "Detail 7");
  assert.equal(document.querySelectorAll("title").length, 1);
  // The layout kept its local state and its instance...
  assert.equal(text("layout-clicks"), "1");
  assert.deepEqual(lifecycle, { layoutMounts: 1, layoutUnmounts: 0 });
  // ...while picking up the render data the server sent for it.
  assert.equal(text("section"), "items");
  assert.deepEqual(window.SERVER_DATA, serverDataFor(new URL("/detail/7", ORIGIN)));
  assert.equal(requests.at(-1).headers["X-Mountaineer-Navigate"], "1");
});

test("back navigation restores the previous page in the same tree", async () => {
  history.back();
  await waitFor(() => text("page") === "home hello", "home page after back");
  assert.equal(location.pathname, "/");
  assert.equal(document.title, "Home");
  assert.equal(text("section"), "front");
  assert.deepEqual(lifecycle, { layoutMounts: 1, layoutUnmounts: 0 });
});

test("navigate() from code goes through the router", async () => {
  await window.__MOUNTAINEER_ROUTER__.navigate("/detail/7", { replace: true });
  assert.equal(text("page"), "detail 7");
  assert.equal(location.pathname, "/detail/7");
  assert.deepEqual(lifecycle, { layoutMounts: 1, layoutUnmounts: 0 });
});

test("hovering a link prefetches the page once", async () => {
  const before = requests.length;
  document
    .getElementById("to-home")
    .dispatchEvent(new dom.window.MouseEvent("pointerover", { bubbles: true }));
  await waitFor(() => requests.length === before + 1, "prefetch request");

  click("to-home");
  await waitFor(() => text("page") === "home hello", "home page");
  assert.equal(requests.length, before + 1);
});

const leftToBrowser = (id) => {
  const event = new dom.window.MouseEvent("click", {
    bubbles: true,
    cancelable: true,
    button: 0,
  });
  let routerPrevented = null;
  // Runs after the router's listener: record whether it took the click, then
  // stop jsdom from attempting a real navigation.
  document.addEventListener(
    "click",
    (e) => {
      routerPrevented = e.defaultPrevented;
      e.preventDefault();
    },
    { once: true },
  );
  document.getElementById(id).dispatchEvent(event);
  return routerPrevented === false;
};

test("links marked for a full reload are left to the browser", () => {
  const before = requests.length;
  assert.ok(leftToBrowser("to-reload"));
  assert.equal(requests.length, before);
  assert.equal(location.pathname, "/");
});

const hover = (id) =>
  document
    .getElementById(id)
    .dispatchEvent(new dom.window.MouseEvent("pointerover", { bubbles: true }));

test("links inside a data-mountaineer-reload element are left to the browser", async () => {
  const before = requests.length;
  hover("zone-reload");
  assert.ok(leftToBrowser("zone-reload"));
  await new Promise((resolve) => setTimeout(resolve, 20));
  // Not prefetched either: the browser will load the page itself.
  assert.equal(requests.length, before);
  assert.equal(location.pathname, "/");
});

test('data-mountaineer-reload="false" hands links back to the router', async () => {
  click("zone-routed");
  await waitFor(() => text("page") === "detail 9", "routed page");
  assert.equal(location.pathname, "/detail/9");
  assert.deepEqual(lifecycle, { layoutMounts: 1, layoutUnmounts: 0 });

  await window.__MOUNTAINEER_ROUTER__.navigate("/", { replace: true });
  await waitFor(() => text("page") === "home hello", "home page");
});

test("navigate() with reload loads a new document", async () => {
  const before = requests.length;
  const loads = browserNavigations.length;
  await window.__MOUNTAINEER_ROUTER__.navigate("/detail/7", { reload: true });
  assert.equal(browserNavigations.length, loads + 1);
  assert.equal(requests.length, before);
  assert.equal(text("page"), "home hello");
});

test("links to URLs that aren't pages are never fetched by the router", async () => {
  const before = requests.length;
  document
    .getElementById("to-logout")
    .dispatchEvent(new dom.window.MouseEvent("pointerover", { bubbles: true }));
  assert.ok(leftToBrowser("to-logout"));
  await new Promise((resolve) => setTimeout(resolve, 20));
  assert.equal(requests.length, before);
});

test("a page that redirects to another origin is left to the browser", async () => {
  const before = requests.length;
  const loads = browserNavigations.length;
  hover("to-offsite");
  await waitFor(() => requests.length === before + 1, "prefetch request");
  await new Promise((resolve) => setTimeout(resolve, 20));
  // Nothing the other origin's payload names is loaded ahead of the click...
  assert.equal(globalThis.offsiteBundleRan, undefined);

  click("to-offsite");
  await waitFor(() => browserNavigations.length === loads + 1, "browser navigation");
  // ...or when the link is followed: the browser loads that page itself.
  assert.equal(globalThis.offsiteBundleRan, undefined);
  assert.equal(document.querySelector('link[rel="stylesheet"]'), null);
  assert.equal(location.pathname, "/");
  assert.equal(text("page"), "home hello");
});

test("location hooks follow navigation in the same render as the page", async () => {
  layoutRenders.length = 0;
  click("to-notes");
  await waitFor(() => text("page") === "detail 9", "notes page");

  assert.equal(text("location"), "/detail/9?tab=notes&tag=a&tag=b%20c");
  assert.deepEqual(JSON.parse(text("route")), {
    route: "/detail/{item_id}/",
    params: { item_id: "9" },
    tab: "notes",
    tags: ["a", "b c"],
  });
  // The layout never rendered its new data with the old location, or the
  // other way around.
  const sections = { "/": "front", "/detail/9": "items" };
  for (const [section, pathname] of layoutRenders) {
    assert.equal(section, sections[pathname], `${section} rendered at ${pathname}`);
  }
});

test("navigation pending is true until the next page is on screen", async () => {
  let release;
  serverGate = new Promise((resolve) => {
    release = resolve;
  });
  const done = window.__MOUNTAINEER_ROUTER__.navigate("/detail/7");
  await waitFor(() => text("pending") === "true", "pending state");
  assert.equal(text("page"), "detail 9");

  serverGate = null;
  release();
  await done;
  assert.equal(text("pending"), "false");
  assert.equal(text("page"), "detail 7");
  assert.deepEqual(JSON.parse(text("route")).params, { item_id: "7" });
});

test("an error.tsx shows its UI in place of the failing page", async () => {
  await window.__MOUNTAINEER_ROUTER__.navigate("/flaky/1");
  await waitFor(() => text("error-message") === "flaky 1 failed", "error UI");

  assert.equal(location.pathname, "/flaky/1");
  assert.equal(text("page"), undefined);
  // The layout above the error.tsx kept rendering, with the new page's data.
  assert.equal(text("section"), "flaky");
  assert.deepEqual(lifecycle, { layoutMounts: 1, layoutUnmounts: 0 });
});

test("moving to another page under the same error.tsx clears the error", async () => {
  await window.__MOUNTAINEER_ROUTER__.navigate("/flaky/2");
  await waitFor(() => text("page") === "flaky 2 ok", "next page");
  assert.equal(text("error"), undefined);
});

test("retry() fetches the page again and renders it once it works", async () => {
  await window.__MOUNTAINEER_ROUTER__.navigate("/flaky/1");
  await waitFor(() => text("error") !== undefined, "error UI");

  pages["/flaky/1"].serverData.Flaky.broken = false;
  const before = requests.length;
  click("retry");
  await waitFor(() => text("page") === "flaky 1 ok", "recovered page");
  assert.equal(requests.length, before + 1);
  assert.equal(location.pathname, "/flaky/1");
  assert.deepEqual(lifecycle, { layoutMounts: 1, layoutUnmounts: 0 });
});

// Leaves the app torn down, so it runs last.
test("a page error no error.tsx handles reloads the page", async () => {
  const loads = browserNavigations.length;
  await window.__MOUNTAINEER_ROUTER__.navigate("/crash");
  await waitFor(() => browserNavigations.length === loads + 1, "page reload");
  assert.equal(location.pathname, "/crash");
});
