import { test } from "node:test";
import assert from "node:assert/strict";
import React from "react";
import { renderToString } from "react-dom/server";
import { JSDOM } from "jsdom";

const ORIGIN = "http://app.test";

const pages = {
  "/": {
    bundle: new URL("./pages/home.mjs", import.meta.url).href,
    title: "Home",
    serverData: { Layout: { section: "front" }, Home: { greeting: "hello" } },
  },
  "/detail/7": {
    bundle: new URL("./pages/detail.mjs", import.meta.url).href,
    title: "Detail 7",
    serverData: { Layout: { section: "items" }, Detail: { item_id: "7" } },
  },
};

const head = (title) => `<title>${title}</title>`;

// Server-render the first page so hydration has real markup to attach to.
const { Layout, Home } = await import("./components.mjs");
globalThis.window = { SERVER_DATA: pages["/"].serverData };
const ssr = renderToString(
  React.createElement(Layout, null, React.createElement(Home)),
);

const dom = new JSDOM(
  `<!DOCTYPE html><html><head>
<meta name="mountaineer-head" content="start" />${head("Home")}<meta name="mountaineer-head" content="end" />
</head><body><div id="root">${ssr}</div>
<script>var MOUNTAINEER_ROUTES = ["/", "/detail/{item_id}/"];</script></body></html>`,
  { url: `${ORIGIN}/`, pretendToBeVisual: true, runScripts: "dangerously" },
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
dom.window.SERVER_DATA = pages["/"].serverData;
dom.window.scrollTo = () => {};

const requests = [];
globalThis.fetch = async (input, init) => {
  const url = new URL(input, ORIGIN);
  requests.push({ url: url.pathname, headers: init?.headers ?? {} });
  const page = pages[url.pathname];
  if (!page) {
    return new Response("missing", { status: 404 });
  }
  const response = new Response(
    JSON.stringify({
      head: head(page.title),
      server_data: page.serverData,
      client_imports: [page.bundle],
    }),
    { headers: { "X-Mountaineer-Navigate": "1" } },
  );
  Object.defineProperty(response, "url", { value: url.href });
  return response;
};

const { lifecycle } = await import("./components.mjs");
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
  assert.deepEqual(window.SERVER_DATA, pages["/detail/7"].serverData);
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

test("links to URLs that aren't pages are never fetched by the router", async () => {
  const before = requests.length;
  document
    .getElementById("to-logout")
    .dispatchEvent(new dom.window.MouseEvent("pointerover", { bubbles: true }));
  assert.ok(leftToBrowser("to-logout"));
  await new Promise((resolve) => setTimeout(resolve, 20));
  assert.equal(requests.length, before);
});
