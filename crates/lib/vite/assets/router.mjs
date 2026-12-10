// Mountaineer's client router. Every page bundle in one build shares this module,
// so the first page to load owns the only React root. Later navigations fetch the
// next page's render data as JSON, import its bundle, and re-render the same root:
// layouts that both pages share stay mounted and only what differs below them
// changes.
import React from "react";
import { hydrateRoot } from "react-dom/client";
import { flushSync } from "react-dom";

export const NAVIGATION_HEADER = "X-Mountaineer-Navigate";
const SERVER_DATA_EVENT = "mountaineer:server-data";
const PENDING_EVENT = "mountaineer:navigate-pending";
const ROUTER_GLOBAL = "__MOUNTAINEER_ROUTER__";
const HEAD_MARKER = 'meta[name="mountaineer-head"]';
const PREFETCH_TTL_MS = 10_000;

let router = null;
const ERROR_BOUNDARY = Symbol.for("mountaineer.errorBoundary");
const errorBoundaries = new WeakMap();

/*
 * Called by every page entrypoint with its components ordered from outermost
 * layout to page. Only the first call on a document hydrates; bundles that are
 * imported later by a navigation just hand back their components.
 */
export function mount(components) {
  if (typeof window === "undefined" || window[ROUTER_GLOBAL]) {
    return;
  }
  router = createRouter(components);
  window[ROUTER_GLOBAL] = router;
}

export function getRouter() {
  return router;
}

/*
 * Wraps an error.tsx component in an error boundary. Page entries call this
 * for every error.tsx that covers them; the same file always gets the same
 * boundary, so it stays mounted across pages like a layout does.
 */
export function errorBoundary(Fallback) {
  const existing = errorBoundaries.get(Fallback);
  if (existing) return existing;

  class Boundary extends React.Component {
    constructor(props) {
      super(props);
      this.state = { error: null, resetKey: props.resetKey };
      this.reset = () => this.setState({ error: null });
      // Fetches the page's render data again before rendering it, for errors
      // caused by data that may since have changed.
      this.retry = async () => {
        await router?.refresh();
        this.reset();
      };
    }

    static getDerivedStateFromError(error) {
      return { error };
    }

    static getDerivedStateFromProps(props, state) {
      // Moving to another page clears the error, as it would on a full load.
      return props.resetKey === state.resetKey
        ? null
        : { error: null, resetKey: props.resetKey };
    }

    render() {
      if (this.state.error === null) return this.props.children;
      return React.createElement(Fallback, {
        error: this.state.error,
        reset: this.reset,
        retry: this.retry,
      });
    }
  }
  Boundary.displayName = `ErrorBoundary(${Fallback.displayName || Fallback.name || "error"})`;
  Boundary[ERROR_BOUNDARY] = true;
  errorBoundaries.set(Fallback, Boundary);
  return Boundary;
}

/*
 * Catches what no error.tsx handled. A page that fails to render after a
 * client navigation is loaded again by the browser, so the server renders it
 * and the rest of the app comes back. Errors on the first render keep React's
 * default behavior: a full load is what just failed.
 */
class NavigationErrorBoundary extends React.Component {
  constructor(props) {
    super(props);
    this.state = { error: null };
  }

  static getDerivedStateFromError(error) {
    return { error };
  }

  componentDidCatch(error) {
    if (this.props.navigated) {
      console.error("Mountaineer page failed to render, reloading it", error);
      location.reload();
    }
  }

  render() {
    if (this.state.error === null) return this.props.children;
    if (!this.props.navigated) throw this.state.error;
    return null;
  }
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
        : component[ERROR_BOUNDARY]
          ? { resetKey: pageKey }
          : null;
    element = React.createElement(component, props, element);
  }
  return element;
}

function createRouter(initialComponents) {
  const rootNode = document.getElementById("root");
  if (!rootNode) throw new Error("Mountaineer root element is missing");

  let setRoute = null;
  const routes = compileRoutes(window.MOUNTAINEER_ROUTES);
  let currentUrl = currentLocation();
  let navigationId = 0;
  let activeController = null;
  // Each history entry carries a key under which its scroll position is saved,
  // so back and forward land where the reader left off.
  let scrollKey = history.state?.mountaineer?.scroll ?? entryKey();
  const prefetches = new Map();
  // True from the start of a navigation until its page is on screen. A
  // navigation that hands off to a full page load stays pending until the
  // document goes away.
  let pending = false;
  const options = {
    viewTransitions: false,
    prefetch: true,
    // Set by configureRouter() calls that ran before the router started.
    ...window.__MOUNTAINEER_ROUTER_OPTIONS__,
  };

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

  const initialRoute = {
    components: initialComponents,
    pageKey: location.pathname,
    navigated: false,
  };
  hydrateRoot(
    rootNode,
    React.createElement(RouterRoot, { initial: initialRoute }),
  );

  history.scrollRestoration = "manual";
  history.replaceState(
    { ...(history.state ?? {}), mountaineer: { scroll: scrollKey } },
    "",
  );

  async function fetchPage(url, signal) {
    const response = await fetch(url, {
      headers: { [NAVIGATION_HEADER]: "1", Accept: "application/json" },
      credentials: "same-origin",
      signal,
    });
    if (
      !response.ok ||
      response.headers.get(NAVIGATION_HEADER) !== "1"
    ) {
      // Anything that isn't a page payload (an error page, a redirect off the
      // app, a raw response) has to be loaded by the browser itself.
      return { fallback: response.url || url };
    }
    const payload = await response.json();
    const finalUrl = new URL(response.url || url, location.href);
    // fetch() drops the fragment, so carry it over unless a redirect moved us.
    const requested = new URL(url, location.href);
    if (!response.redirected) finalUrl.hash = requested.hash;
    return { payload, url: finalUrl.href };
  }

  async function loadComponents(payload) {
    for (const source of payload.client_imports) {
      const module = await import(/* @vite-ignore */ source);
      if (module.components) {
        // A bundle from another build (a plugin, or a deploy newer than this
        // page) brings its own React and router, so it can't join this tree.
        return module.router === router ? module.components : null;
      }
    }
    return null;
  }

  function takePrefetch(url) {
    const entry = prefetches.get(url);
    prefetches.delete(url);
    if (!entry || Date.now() - entry.time > PREFETCH_TTL_MS) return null;
    return entry.promise;
  }

  function prefetch(url) {
    const target = routableUrl(url);
    if (!target) return;
    const key = target.href;
    const existing = prefetches.get(key);
    if (existing && Date.now() - existing.time <= PREFETCH_TTL_MS) return;
    const promise = fetchPage(key).then(async (result) => {
      if (result.payload) {
        // Warm the module cache too, so the click doesn't wait on the bundle.
        await loadComponents(result.payload).catch(() => null);
      }
      return result;
    });
    promise.catch(() => prefetches.delete(key));
    prefetches.set(key, { time: Date.now(), promise });
  }

  async function navigate(
    url,
    { replace = false, scroll = true, viewTransition, reload = false } = {},
  ) {
    const target = reload ? null : routableUrl(url);
    if (!target) {
      if (replace) {
        location.replace(url);
      } else {
        location.assign(url);
      }
      return;
    }
    await go(target.href, {
      mode: replace ? "replace" : "push",
      scroll,
      viewTransition: viewTransition ?? options.viewTransitions,
    });
  }

  async function go(url, { mode, scroll, viewTransition, restoreScroll }) {
    const id = ++navigationId;
    activeController?.abort();
    const controller = new AbortController();
    activeController = controller;
    emit("mountaineer:navigate-start", { url });
    setPending(true);

    try {
      const result = await (takePrefetch(url) ?? fetchPage(url, controller.signal));
      if (id !== navigationId) return;
      if (!result.payload) {
        hardNavigate(result.fallback, mode);
        return;
      }
      const components = await loadComponents(result.payload);
      if (id !== navigationId) return;
      if (!components) {
        hardNavigate(result.url, mode);
        return;
      }
      const head = await prepareHead(result.payload.head);
      if (id !== navigationId) return;

      const finalUrl = new URL(result.url);
      if (mode === "push") {
        saveScroll();
        scrollKey = entryKey();
        history.pushState({ mountaineer: { scroll: scrollKey } }, "", finalUrl.href);
      } else if (mode === "replace") {
        history.replaceState(
          { ...(history.state ?? {}), mountaineer: { scroll: scrollKey } },
          "",
          finalUrl.href,
        );
      }
      currentUrl = currentLocation();

      const commit = () => {
        flushSync(() => {
          // Cleared in the same render that shows the page, so loading UI and
          // the new page never disagree.
          setPending(false);
          window.SERVER_DATA = result.payload.server_data;
          window.dispatchEvent(
            new CustomEvent(SERVER_DATA_EVENT, {
              detail: result.payload.server_data,
            }),
          );
          setRoute({ components, pageKey: finalUrl.pathname, navigated: true });
        });
        head.commit();
        if (restoreScroll) {
          window.scrollTo(restoreScroll.x, restoreScroll.y);
        } else if (scroll) {
          scrollToTarget(finalUrl.hash);
        }
      };

      if (viewTransition && document.startViewTransition) {
        await document.startViewTransition(commit).updateCallbackDone;
      } else {
        commit();
      }
      emit("mountaineer:navigate-end", { url: finalUrl.href });
    } catch (error) {
      if (controller.signal.aborted || id !== navigationId) return;
      console.error("Mountaineer navigation failed, reloading the page", error);
      hardNavigate(url, mode);
    } finally {
      if (activeController === controller) activeController = null;
    }
  }

  function setPending(value) {
    if (pending === value) return;
    pending = value;
    emit(PENDING_EVENT, { pending });
  }

  function hardNavigate(url, mode) {
    if (mode === "pop") {
      location.reload();
    } else if (mode === "replace") {
      location.replace(url);
    } else {
      location.assign(url);
    }
  }

  function saveScroll() {
    sessionStorage.setItem(
      scrollStorageKey(scrollKey),
      JSON.stringify({ x: window.scrollX, y: window.scrollY }),
    );
  }

  function savedScroll(key) {
    try {
      return JSON.parse(sessionStorage.getItem(scrollStorageKey(key)) ?? "null");
    } catch {
      return null;
    }
  }

  // Only the app's own page routes are fetched: any other URL, such as a
  // FastAPI endpoint with side effects, is left to the browser so the router
  // never requests it on its own.
  function routableUrl(url) {
    const target = sameOriginUrl(url);
    if (!target) return null;
    return routes.some((route) => route.test(target.pathname)) ? target : null;
  }

  window.addEventListener("pagehide", saveScroll);
  // Coming back to this document from the back/forward cache: the full load it
  // was waiting on happened in another document.
  window.addEventListener("pageshow", (event) => {
    if (event.persisted) setPending(false);
  });

  window.addEventListener("popstate", (event) => {
    const next = currentLocation();
    if (next === currentUrl) {
      // Only the fragment changed; the browser has already scrolled to it.
      return;
    }
    saveScroll();
    const state = event.state?.mountaineer;
    if (state) scrollKey = state.scroll;
    currentUrl = next;
    go(location.href, {
      mode: "pop",
      scroll: true,
      viewTransition: options.viewTransitions,
      restoreScroll: state ? savedScroll(state.scroll) : null,
    });
  });

  document.addEventListener("click", (event) => {
    const anchor = navigableAnchor(event);
    if (!anchor || !routableUrl(anchor.href)) return;
    const target = new URL(anchor.href);
    if (
      target.pathname === location.pathname &&
      target.search === location.search &&
      target.hash
    ) {
      // Same-page anchor: the browser handles scrolling and history.
      return;
    }
    event.preventDefault();
    navigate(target.href, {
      replace: anchor.hasAttribute("data-mountaineer-replace"),
      viewTransition: anchor.hasAttribute("data-mountaineer-view-transition")
        ? true
        : undefined,
    });
  });

  const prefetchFromEvent = (event) => {
    if (!options.prefetch) return;
    const anchor = event.target?.closest?.("a[href]");
    if (!anchor || !isNavigableAnchor(anchor) || !routableUrl(anchor.href)) {
      return;
    }
    if (anchor.getAttribute("data-mountaineer-prefetch") === "false") return;
    prefetch(anchor.href);
  };
  document.addEventListener("pointerover", prefetchFromEvent, { passive: true });
  document.addEventListener("focusin", prefetchFromEvent, { passive: true });

  // Fetches the current page's render data again and re-renders it in place.
  function refresh() {
    return go(location.href, {
      mode: "replace",
      scroll: false,
      viewTransition: false,
    });
  }

  return {
    navigate,
    prefetch,
    refresh,
    configure(next) {
      Object.assign(options, next);
    },
    get pending() {
      return pending;
    },
  };
}

/*
 * Head tags that come from page metadata sit between two marker tags. New tags
 * are parsed up front so stylesheets can finish loading before the swap, and
 * tags that both pages share are left in place.
 */
async function prepareHead(html) {
  const [start, end] = document.querySelectorAll(HEAD_MARKER);
  if (!start || !end) return { commit() {} };

  const current = [];
  for (let node = start.nextSibling; node && node !== end; node = node.nextSibling) {
    current.push(node);
  }

  const template = document.createElement("template");
  template.innerHTML = html;
  const incoming = Array.from(template.content.childNodes).filter(
    (node) => node.nodeType === Node.ELEMENT_NODE,
  );

  const kept = new Set();
  const added = [];
  for (const node of incoming) {
    const match = current.find(
      (existing) => !kept.has(existing) && existing.isEqualNode(node),
    );
    if (match) {
      kept.add(match);
    } else {
      added.push(executable(node));
    }
  }

  const stylesheets = added.filter(
    (node) => node.tagName === "LINK" && node.rel === "stylesheet",
  );
  await Promise.all(
    stylesheets.map(
      (link) =>
        new Promise((resolve) => {
          link.addEventListener("load", resolve, { once: true });
          link.addEventListener("error", resolve, { once: true });
          end.before(link);
        }),
    ),
  );

  return {
    commit() {
      for (const node of current) {
        if (!kept.has(node)) node.remove();
      }
      for (const node of added) {
        if (!stylesheets.includes(node)) end.before(node);
      }
    },
  };
}

function executable(node) {
  // Parsed scripts never run; a script created through the DOM does.
  if (node.tagName !== "SCRIPT") return node;
  const script = document.createElement("script");
  for (const attribute of node.attributes) {
    script.setAttribute(attribute.name, attribute.value);
  }
  script.textContent = node.textContent;
  return script;
}

function navigableAnchor(event) {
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

// data-mountaineer-reload applies to the link and everything inside the
// element that carries it. data-mountaineer-reload="false" hands a part of
// that element back to the router.
function reloadRequested(anchor) {
  const scope = anchor.closest("[data-mountaineer-reload]");
  return scope !== null && scope.getAttribute("data-mountaineer-reload") !== "false";
}

function isNavigableAnchor(anchor) {
  if (!(anchor instanceof HTMLAnchorElement)) return false;
  if (anchor.target && anchor.target !== "_self") return false;
  if (anchor.hasAttribute("download")) return false;
  if (reloadRequested(anchor)) return false;
  if ((anchor.getAttribute("rel") ?? "").split(/\s+/).includes("external")) {
    return false;
  }
  return sameOriginUrl(anchor.href) !== null;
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

/*
 * Turns route patterns in FastAPI's syntax ("/items/{item_id}",
 * "/files/{rest:path}") into matchers. A trailing slash is optional, since the
 * server redirects between the two forms.
 */
function compileRoutes(patterns) {
  return (patterns ?? []).map((pattern) => {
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
}

function currentLocation() {
  return location.pathname + location.search;
}

function scrollToTarget(hash) {
  if (hash) {
    const id = decodeURIComponent(hash.slice(1));
    const element = document.getElementById(id);
    if (element) {
      element.scrollIntoView();
      return;
    }
  }
  window.scrollTo(0, 0);
}

function entryKey() {
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`;
}

function scrollStorageKey(key) {
  return `mountaineer:scroll:${key}`;
}

function emit(name, detail) {
  window.dispatchEvent(new CustomEvent(name, { detail }));
}
