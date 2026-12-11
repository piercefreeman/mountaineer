// Mountaineer's client router. Every page bundle in one build shares this module,
// so the first page to load owns the only React root. Later navigations fetch the
// next page's render data as JSON, import its bundle, and re-render the same root:
// layouts that both pages share stay mounted and only what differs below them
// changes.
//
//   navigation.mjs  navigation state: history, pending, link and back/forward handling
//   pages.mjs       fetching a page's render data and bundle, and prefetching
//   tree.mjs        the React root that pages render into
//   boundaries.mjs  error.tsx boundaries, and reloading pages that fail to render
//   head.mjs        swapping the head tags that come from page metadata
//   links.mjs       which links and URLs the router handles
//   scroll.mjs      saving and restoring scroll positions
//   events.mjs      events the router dispatches on window
//   instance.mjs    the one router a document runs
import { createRouter } from "./navigation.mjs";
import { documentHasRouter, getRouter, setRouter } from "./instance.mjs";

export { errorBoundary } from "./boundaries.mjs";
export { NAVIGATION_HEADER } from "./pages.mjs";
export { getRouter };

/*
 * Called by every page entrypoint with its components ordered from outermost
 * layout to page. Only the first call on a document hydrates; bundles that are
 * imported later by a navigation just hand back their components.
 */
export function mount(components) {
  if (typeof window === "undefined" || documentHasRouter()) {
    return;
  }
  setRouter(createRouter(components));
}
