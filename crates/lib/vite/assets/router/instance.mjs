// The router a document runs. Page bundles from this build share this module
// and so share the instance; a bundle from another build carries its own copy,
// which pages.mjs uses to tell the two apart.
const ROUTER_GLOBAL = "__MOUNTAINEER_ROUTER__";

let router = null;

export function getRouter() {
  return router;
}

export function setRouter(next) {
  router = next;
  window[ROUTER_GLOBAL] = next;
}

export function documentHasRouter() {
  return Boolean(window[ROUTER_GLOBAL]);
}
