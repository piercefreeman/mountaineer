// Stand-ins for a Mountaineer layout and two pages. They read and subscribe to
// render data the same way generated useServer hooks do.
import React, { useEffect, useState } from "react";

export const lifecycle = { layoutMounts: 0, layoutUnmounts: 0 };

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
      React.createElement(
        "button",
        { id: "layout-clicks", onClick: () => setClicks((value) => value + 1) },
        String(clicks),
      ),
      React.createElement("a", { id: "to-home", href: "/" }, "Home"),
      React.createElement("a", { id: "to-detail", href: "/detail/7" }, "Detail"),
      React.createElement(
        "a",
        { id: "to-reload", href: "/detail/8", "data-mountaineer-reload": "" },
        "Reload",
      ),
      React.createElement("a", { id: "to-logout", href: "/logout" }, "Log out"),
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
  return React.createElement("h1", { id: "page" }, `detail ${data.item_id}`);
}
