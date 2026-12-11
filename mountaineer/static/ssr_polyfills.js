class TextEncoder {
  /*
   * We provide a stub polyfill of TextEncoder because it's not bundled
   * with the V8 runtime. New versions of ReactDOM Server require this for the
   * require_react_dom_server_browser_development plugin.
   */
  constructor() {}
  encode(str) {
    return str;
  }
}

Intl.Locale = undefined;

if (typeof globalThis.queueMicrotask !== "function") {
  /*
   * Browsers and Node provide queueMicrotask, but bare V8 doesn't. Libraries
   * such as Motion call it while their modules load. V8 runs promise
   * callbacks as microtasks, so this schedules the callback the same way.
   */
  globalThis.queueMicrotask = (callback) => {
    Promise.resolve().then(callback);
  };
}
