// Stand-ins for a Mountaineer layout and two pages. They read and subscribe to
// render data the same way generated useServer hooks do.
import React, { useEffect, useState } from "react";
import { useLocation, useNavigationPending } from "./location.ts";

export const lifecycle = { layoutMounts: 0, layoutUnmounts: 0 };
// Every layout render's own render data next to the location it saw.
export const layoutRenders = [];

const useServerData = (key) => {
  const [state, setState] = useState(window.SERVER_DATA[key]);
  useEffect(() => {
    const handler = (event) => {
      if (key in event.detail) setState(event.detail[key]);
    };
    window.addEventListener("mountaineer:server-data", handler);
    return () => window.removeEventListener("mountaineer:server-data", handler);
  }, [key]);
  return state;
};

export function Layout({ children }) {
  const data = useServerData("Layout");
  const location = useLocation();
  const pending = useNavigationPending();
  layoutRenders.push([data.section, location.pathname]);
  const [clicks, setClicks] = useState(0);
  useEffect(() => {
    lifecycle.layoutMounts += 1;
    return () => {
      lifecycle.layoutUnmounts += 1;
    };
  }, []);
  return React.createElement(
    "div",
    null,
    React.createElement(
      "nav",
      null,
      React.createElement("span", { id: "section" }, data.section),
      React.createElement("span", { id: "location" }, location.pathname + location.search),
      React.createElement("span", { id: "pending" }, String(pending)),
      React.createElement(
        "button",
        { id: "layout-clicks", onClick: () => setClicks((value) => value + 1) },
        String(clicks),
      ),
      React.createElement("a", { id: "to-home", href: "/" }, "Home"),
      React.createElement("a", { id: "to-detail", href: "/detail/7" }, "Detail"),
      React.createElement(
        "a",
        { id: "to-notes", href: "/detail/9?tab=notes&tag=a&tag=b%20c" },
        "Notes",
      ),
      React.createElement(
        "a",
        { id: "to-reload", href: "/detail/8", "data-mountaineer-reload": "" },
        "Reload",
      ),
      React.createElement("a", { id: "to-logout", href: "/logout" }, "Log out"),
      React.createElement(
        "a",
        { id: "to-offsite", href: "/go?next=http://elsewhere.test/page" },
        "Offsite",
      ),
      React.createElement(
        "nav",
        { "data-mountaineer-reload": "" },
        React.createElement("a", { id: "zone-reload", href: "/detail/7" }, "Zone"),
        React.createElement(
          "div",
          { "data-mountaineer-reload": "false" },
          React.createElement("a", { id: "zone-routed", href: "/detail/9" }, "Routed"),
        ),
      ),
    ),
    React.createElement("main", null, children),
  );
}

export function Home() {
  const data = useServerData("Home");
  return React.createElement("h1", { id: "page" }, `home ${data.greeting}`);
}

export function Detail() {
  const data = useServerData("Detail");
  const { params, route, searchParams } = useLocation();
  return React.createElement(
    React.Fragment,
    null,
    React.createElement("h1", { id: "page" }, `detail ${data.item_id}`),
    React.createElement(
      "span",
      { id: "route" },
      JSON.stringify({
        route,
        params,
        tab: searchParams.get("tab"),
        tags: searchParams.getAll("tag"),
      }),
    ),
  );
}

// Stand-in for an error.tsx: Next-style props, rendered in place of the page.
export function ErrorView({ error, retry }) {
  return React.createElement(
    "div",
    { id: "error" },
    React.createElement("p", { id: "error-message" }, error.message),
    React.createElement("button", { id: "retry", onClick: retry }, "Retry"),
  );
}

export function Flaky() {
  const data = useServerData("Flaky");
  if (data.broken) throw new Error(`flaky ${data.item} failed`);
  return React.createElement("h1", { id: "page" }, `flaky ${data.item} ok`);
}

export function Crash() {
  throw new Error("crash");
}
