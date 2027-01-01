import { getRouter } from "./instance.mjs";

export const NAVIGATION_HEADER = "X-Mountaineer-Navigate";
const PREFETCH_TTL_MS = 10_000;

/*
 * Requests a page's render data. Anything that isn't a page payload (an error
 * page, a redirect off the app, a raw response) comes back as a fallback URL
 * for the browser to load itself.
 */
export async function fetchPage(url, signal) {
  const response = await fetch(url, {
    headers: { [NAVIGATION_HEADER]: "1", Accept: "application/json" },
    credentials: "same-origin",
    signal,
  });
  const finalUrl = new URL(response.url || url, location.href);
  if (
    !response.ok ||
    // A redirect can leave the app, and the server it lands on can allow the
    // request and answer with a payload of its own. A payload names scripts to
    // import and head tags to insert, so only this origin's is ever read.
    finalUrl.origin !== location.origin ||
    response.headers.get(NAVIGATION_HEADER) !== "1"
  ) {
    return { fallback: response.url || url };
  }
  const payload = await response.json();
  // fetch() drops the fragment, so carry it over unless a redirect moved us.
  const requested = new URL(url, location.href);
  if (!response.redirected) finalUrl.hash = requested.hash;
  return { payload, url: finalUrl.href };
}

/*
 * Imports the page's bundle and returns its components, or null when the
 * bundle can't join this document's React tree.
 */
export async function loadComponents(payload) {
  for (const source of payload.client_imports) {
    if (!fromTrustedOrigin(source)) {
      // The browser loads the page itself instead, and runs only what the
      // page's own HTML includes.
      return null;
    }
    const module = await import(/* @vite-ignore */ source);
    if (module.components) {
      // A bundle from another build (a plugin, or a deploy newer than this
      // page) brings its own React and router, so it can't join this tree.
      return module.router === getRouter() ? module.components : null;
    }
  }
  return null;
}

/*
 * Page bundles only come from this page's origin, or from the one that served
 * the router itself, for apps whose static files live on a CDN.
 */
function fromTrustedOrigin(source) {
  const origin = new URL(source, location.href).origin;
  return origin === location.origin || origin === new URL(import.meta.url).origin;
}

/*
 * Pages fetched ahead of a click. Each result is used by at most one
 * navigation, and only while it's fresh.
 */
export function createPrefetches() {
  const entries = new Map();

  return {
    start(url) {
      const existing = entries.get(url);
      if (existing && Date.now() - existing.time <= PREFETCH_TTL_MS) return;
      const promise = fetchPage(url).then(async (result) => {
        if (result.payload) {
          // Warm the module cache too, so the click doesn't wait on the bundle.
          await loadComponents(result.payload).catch(() => null);
        }
        return result;
      });
      promise.catch(() => entries.delete(url));
      entries.set(url, { time: Date.now(), promise });
    },

    take(url) {
      const entry = entries.get(url);
      entries.delete(url);
      if (!entry || Date.now() - entry.time > PREFETCH_TTL_MS) return null;
      return entry.promise;
    },
  };
}
