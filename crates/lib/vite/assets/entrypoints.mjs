import { readFileSync } from "node:fs";

const ENTRY_PREFIX = "virtual:mountaineer-entry:";
const RESOLVED_ENTRY_PREFIX = `\0${ENTRY_PREFIX}`;
// Every page entry imports the router through one virtual module, so a build
// emits it as a single shared chunk and all pages talk to the same instance.
// Development hydration also goes through it: `import("@id/react")` would
// bypass the dep optimizer (react is aliased to an absolute file) and answer
// 504 Outdated Optimize Dep, while imports inside a virtual module are rewritten
// to the optimized deps with the current hash.
const ROUTER_ID = "virtual:mountaineer-router";
const RESOLVED_ROUTER_ID = `\0${ROUTER_ID}`;
const ROUTER_SOURCE = new URL("./mountaineer-router.mjs", import.meta.url);

export function entrypointInputs(entrypoints) {
  return Object.fromEntries(
    entrypoints.map((entrypoint, index) => [
      entrypoint.name,
      `${ENTRY_PREFIX}${index}`,
    ]),
  );
}

export function mountaineerEntrypoints(entrypoints, target) {
  return {
    name: "mountaineer:entrypoints",
    enforce: "pre",
    resolveId(source) {
      if (source.startsWith(ENTRY_PREFIX) || source === ROUTER_ID) {
        return `\0${source}`;
      }
    },
    load(id) {
      if (id === RESOLVED_ROUTER_ID) {
        return readFileSync(ROUTER_SOURCE, "utf8");
      }
      if (!id.startsWith(RESOLVED_ENTRY_PREFIX)) {
        return;
      }
      const index = Number(id.slice(RESOLVED_ENTRY_PREFIX.length));
      const entrypoint = entrypoints[index];
      if (!entrypoint) {
        throw new Error(`Unknown Mountaineer entrypoint ${id}`);
      }
      return target === "ssr"
        ? ssrSource(entrypoint.views)
        : clientSource(entrypoint.views);
    },
  };
}

export function developmentClientSource(views, styles, base) {
  // Navigations import this module again for each new page, so the refresh
  // preamble only runs for the first one.
  return `
import "${base}@vite/client";
import RefreshRuntime from "${base}@react-refresh";
if (!window.__vite_plugin_react_preamble_installed__) {
  RefreshRuntime.injectIntoGlobalHook(window);
  window.$RefreshReg$ = () => {};
  window.$RefreshSig$ = () => (type) => type;
  window.__vite_plugin_react_preamble_installed__ = true;
}
await Promise.all(${JSON.stringify(styles)}.map((source) => import(source)));
const { mount, getRouter } = await import("${base}@id/${ROUTER_ID}");
const modules = await Promise.all(
  ${JSON.stringify(views)}.map((source) => import(source)),
);
export const components = modules.map((module) => module.default);
mount(components);
export const router = getRouter();
`;
}

function clientSource(views) {
  const imports = views
    .map(
      (view, index) =>
        `import Component${index} from ${JSON.stringify(view)};`,
    )
    .join("\n");
  const components = views.map((_, index) => `Component${index}`).join(", ");
  return `
import { mount, getRouter } from "${ROUTER_ID}";
${imports}
export const components = [${components}];
mount(components);
export const router = getRouter();
`;
}

function ssrSource(views) {
  const imports = views
    .map(
      (view, index) =>
        `import Component${index} from ${JSON.stringify(view)};`,
    )
    .join("\n");
  const components = views.map((_, index) => `Component${index}`).join(", ");
  return `
import React from "react";
import { renderToString } from "react-dom/server.edge";
${imports}
const components = [${components}];
const Entrypoint = () => {
  let element = null;
  for (const Component of [...components].reverse()) {
    element = React.createElement(Component, null, element);
  }
  return element;
};
export const Index = () => renderToString(React.createElement(Entrypoint));
`;
}
