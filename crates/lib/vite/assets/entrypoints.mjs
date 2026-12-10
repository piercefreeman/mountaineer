import { readFileSync } from "node:fs";

const ENTRY_PREFIX = "virtual:mountaineer-entry:";
const RESOLVED_ENTRY_PREFIX = `\0${ENTRY_PREFIX}`;
// Every page entry imports the router through one virtual module, so a build
// emits it as a single shared chunk and all pages talk to the same instance.
// Development hydration also goes through it: `import("@id/react")` would
// bypass the dep optimizer (react is aliased to an absolute file) and answer
// 504 Outdated Optimize Dep, while imports inside a virtual module are rewritten
// to the optimized deps with the current hash.
// The router is split across files in mountaineer-router/. Each file gets
// its own id under the router's, so the imports between them resolve here
// while their imports of react still resolve from the app.
const ROUTER_ID = "virtual:mountaineer-router";
const RESOLVED_ROUTER_ID = `\0${ROUTER_ID}`;
const ROUTER_DIRECTORY = new URL("./mountaineer-router/", import.meta.url);
const ROUTER_INDEX = "index.mjs";

export function entrypointInputs(entrypoints) {
  return Object.fromEntries(
    entrypoints.map((entrypoint, index) => [
      entrypoint.name,
      `${ENTRY_PREFIX}${index}`,
    ]),
  );
}

/*
 * Each entrypoint lists its frames outermost first: layouts, the page last,
 * and the error.tsx files that cover them, marked `error`. Python works out
 * the frames from the views folder; this plugin only turns them into modules.
 */
export function mountaineerEntrypoints(entrypoints, target) {
  return {
    name: "mountaineer:entrypoints",
    enforce: "pre",
    resolveId(source, importer) {
      if (source.startsWith(ENTRY_PREFIX) || source === ROUTER_ID) {
        return `\0${source}`;
      }
      if (importer?.startsWith(RESOLVED_ROUTER_ID) && source.startsWith("./")) {
        return `${RESOLVED_ROUTER_ID}/${source.slice(2)}`;
      }
    },
    load(id) {
      if (id === RESOLVED_ROUTER_ID || id.startsWith(`${RESOLVED_ROUTER_ID}/`)) {
        const file = id.slice(RESOLVED_ROUTER_ID.length + 1) || ROUTER_INDEX;
        return readFileSync(new URL(file, ROUTER_DIRECTORY), "utf8");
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
        ? ssrSource(
            entrypoint.frames
              .filter((frame) => !frame.error)
              .map((frame) => frame.path),
          )
        : clientSource(entrypoint.frames);
    },
  };
}

export function developmentClientSource(frames, styles, base) {
  const url = (file) => `${base}@fs/${file.replaceAll("\\", "/")}`;
  const frameUrls = frames.map((frame) => ({ ...frame, path: url(frame.path) }));
  const styleUrls = styles.map(url);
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
await Promise.all(${JSON.stringify(styleUrls)}.map((source) => import(source)));
const { mount, getRouter, errorBoundary } = await import("${base}@id/${ROUTER_ID}");
const frames = ${JSON.stringify(frameUrls)};
const modules = await Promise.all(frames.map((frame) => import(frame.path)));
export const components = modules.map((module, index) =>
  frames[index].error ? errorBoundary(module.default) : module.default,
);
mount(components);
export const router = getRouter();
`;
}

function clientSource(frames) {
  const imports = frames
    .map(
      (frame, index) =>
        `import Component${index} from ${JSON.stringify(frame.path)};`,
    )
    .join("\n");
  const components = frames
    .map((frame, index) =>
      frame.error ? `errorBoundary(Component${index})` : `Component${index}`,
    )
    .join(", ");
  return `
import { mount, getRouter, errorBoundary } from "${ROUTER_ID}";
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
