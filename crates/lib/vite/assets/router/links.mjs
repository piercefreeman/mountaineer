/*
 * Turns route patterns in FastAPI's syntax ("/items/{item_id}",
 * "/files/{rest:path}") into a test for URLs the router may fetch. Only the
 * app's own page routes match: any other URL, such as a FastAPI endpoint with
 * side effects, is left to the browser so the router never requests it on its
 * own. A trailing slash is optional, since the server redirects between the
 * two forms.
 */
export function routeMatcher(patterns) {
  const routes = (patterns ?? []).map((pattern) => {
    const source = pattern
      .replace(/\/+$/, "")
      .split(/(\{[^}]+\})/)
      .map((part) => {
        if (!part.startsWith("{")) {
          return part.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
        }
        return part.endsWith(":path}") ? ".*" : "[^/]+";
      })
      .join("");
    return new RegExp(`^${source}/?$`);
  });

  return (url) => {
    const target = sameOriginUrl(url);
    if (!target) return null;
    return routes.some((route) => route.test(target.pathname)) ? target : null;
  };
}

/*
 * Parses a URL that navigate() was asked to load. Only web URLs are followed:
 * the browser runs a javascript: URL assigned to location as script, so a
 * navigate() fed from user input, such as a ?next= parameter, would otherwise
 * be a way to run code in the app.
 */
export function webUrl(url) {
  let target;
  try {
    target = new URL(url, location.href);
  } catch {
    throw new TypeError(`navigate() was given an invalid URL: ${url}`);
  }
  if (target.protocol !== "http:" && target.protocol !== "https:") {
    throw new TypeError(
      `navigate() only follows http and https URLs, not ${target.protocol}`,
    );
  }
  return target;
}

// The link a click should navigate to, or null when the browser should handle
// the click itself.
export function navigableAnchor(event) {
  if (
    event.defaultPrevented ||
    event.button !== 0 ||
    event.metaKey ||
    event.ctrlKey ||
    event.shiftKey ||
    event.altKey
  ) {
    return null;
  }
  const anchor = event.target?.closest?.("a[href]");
  return anchor && isNavigableAnchor(anchor) ? anchor : null;
}

export function isNavigableAnchor(anchor) {
  if (!(anchor instanceof HTMLAnchorElement)) return false;
  if (anchor.target && anchor.target !== "_self") return false;
  if (anchor.hasAttribute("download")) return false;
  if (reloadRequested(anchor)) return false;
  if ((anchor.getAttribute("rel") ?? "").split(/\s+/).includes("external")) {
    return false;
  }
  return sameOriginUrl(anchor.href) !== null;
}

// data-mountaineer-reload applies to the link and everything inside the
// element that carries it. data-mountaineer-reload="false" hands a part of
// that element back to the router.
function reloadRequested(anchor) {
  const scope = anchor.closest("[data-mountaineer-reload]");
  return scope !== null && scope.getAttribute("data-mountaineer-reload") !== "false";
}

function sameOriginUrl(url) {
  let target;
  try {
    target = new URL(url, location.href);
  } catch {
    return null;
  }
  if (target.origin !== location.origin) return null;
  if (target.protocol !== "http:" && target.protocol !== "https:") return null;
  return target;
}
