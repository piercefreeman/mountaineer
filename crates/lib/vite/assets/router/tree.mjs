import React from "react";
import { hydrateRoot } from "react-dom/client";
import { NavigationErrorBoundary, isErrorBoundary } from "./boundaries.mjs";

/*
 * Hydrates the server-rendered page into the document's one React root and
 * returns a function that renders a new route into it. A route is the page's
 * components (outermost layout first), the key of the page they render, and
 * whether it was reached by a client navigation.
 */
export function hydrateRoute(rootNode, initialRoute) {
  let setRoute = null;

  function RouterRoot({ initial }) {
    const [route, updateRoute] = React.useState(initial);
    React.useLayoutEffect(() => {
      setRoute = updateRoute;
    }, []);
    return React.createElement(
      NavigationErrorBoundary,
      { navigated: route.navigated },
      buildElement(route.components, route.pageKey),
    );
  }

  hydrateRoot(
    rootNode,
    React.createElement(RouterRoot, { initial: initialRoute }),
  );
  return (route) => setRoute(route);
}

function buildElement(components, pageKey) {
  let element = null;
  const last = components.length - 1;
  for (let index = last; index >= 0; index--) {
    const component = components[index];
    // Only the page is keyed: layouts keep their instance whenever the next
    // page renders the same layout at the same depth. Error boundaries learn
    // the page so they can clear an error when it changes.
    const props =
      index === last && pageKey
        ? { key: pageKey }
        : isErrorBoundary(component)
          ? { resetKey: pageKey }
          : null;
    element = React.createElement(component, props, element);
  }
  return element;
}
