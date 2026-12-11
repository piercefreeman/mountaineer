import { flushSync } from "react-dom";
import {
  NAVIGATE_END_EVENT,
  NAVIGATE_START_EVENT,
  PENDING_EVENT,
  SERVER_DATA_EVENT,
  emit,
} from "./events.mjs";
import { prepareHead } from "./head.mjs";
import {
  isNavigableAnchor,
  navigableAnchor,
  routeMatcher,
  webUrl,
} from "./links.mjs";
import { createPrefetches, fetchPage, loadComponents } from "./pages.mjs";
import { newEntryKey, saveScroll, savedScroll, scrollToTarget } from "./scroll.mjs";
import { hydrateRoute } from "./tree.mjs";

/*
 * Hydrates the first page and takes over navigation for the document: link
 * clicks, back and forward, prefetching, and navigate() and refresh() calls.
 * Returns the object published as window.__MOUNTAINEER_ROUTER__.
 */
export function createRouter(initialComponents) {
  const rootNode = document.getElementById("root");
  if (!rootNode) throw new Error("Mountaineer root element is missing");

  const routableUrl = routeMatcher(window.MOUNTAINEER_ROUTES);
  const prefetches = createPrefetches();
  let currentUrl = currentLocation();
  let navigationId = 0;
  let activeController = null;
  let scrollKey = history.state?.mountaineer?.scroll ?? newEntryKey();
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

  const setRoute = hydrateRoute(rootNode, {
    components: initialComponents,
    pageKey: location.pathname,
    navigated: false,
  });

  history.scrollRestoration = "manual";
  history.replaceState(
    { ...(history.state ?? {}), mountaineer: { scroll: scrollKey } },
    "",
  );

  function prefetch(url) {
    const target = routableUrl(url);
    if (target) prefetches.start(target.href);
  }

  async function navigate(
    url,
    { replace = false, scroll = true, viewTransition, reload = false } = {},
  ) {
    const requested = webUrl(url);
    const target = reload ? null : routableUrl(requested.href);
    if (!target) {
      if (replace) {
        location.replace(requested.href);
      } else {
        location.assign(requested.href);
      }
      return;
    }
    await go(target.href, {
      mode: replace ? "replace" : "push",
      scroll,
      viewTransition: viewTransition ?? options.viewTransitions,
    });
  }

  // Fetches the current page's render data again and re-renders it in place.
  function refresh() {
    return go(location.href, {
      mode: "replace",
      scroll: false,
      viewTransition: false,
    });
  }

  async function go(url, { mode, scroll, viewTransition, restoreScroll }) {
    const id = ++navigationId;
    activeController?.abort();
    const controller = new AbortController();
    activeController = controller;
    emit(NAVIGATE_START_EVENT, { url });
    setPending(true);

    try {
      const result = await (prefetches.take(url) ??
        fetchPage(url, controller.signal));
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
        saveScroll(scrollKey);
        scrollKey = newEntryKey();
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
          emit(SERVER_DATA_EVENT, result.payload.server_data);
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
      emit(NAVIGATE_END_EVENT, { url: finalUrl.href });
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

  window.addEventListener("pagehide", () => saveScroll(scrollKey));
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
    saveScroll(scrollKey);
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
    if (!anchor || !isNavigableAnchor(anchor)) return;
    if (anchor.getAttribute("data-mountaineer-prefetch") === "false") return;
    prefetch(anchor.href);
  };
  document.addEventListener("pointerover", prefetchFromEvent, { passive: true });
  document.addEventListener("focusin", prefetchFromEvent, { passive: true });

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

function hardNavigate(url, mode) {
  if (mode === "pop") {
    location.reload();
  } else if (mode === "replace") {
    location.replace(url);
  } else {
    location.assign(url);
  }
}

function currentLocation() {
  return location.pathname + location.search;
}
