import { createRequire } from "node:module";
import { pathToFileURL } from "node:url";
import path from "node:path";

import {
  developmentClientSource,
  entrypointInputs,
  mountaineerEntrypoints,
} from "./mountaineer-entrypoints.mjs";

const require = createRequire(mountaineer.toolchain_package_json);
const projectRequire = createRequire(
  path.join(mountaineer.frontend_root, "package.json"),
);
const resolveRuntime = (source) => {
  try {
    return projectRequire.resolve(source);
  } catch {
    return require.resolve(source);
  }
};
const { defineConfig } = await import(
  pathToFileURL(require.resolve("vite")).href
);
const react = (
  await import(pathToFileURL(require.resolve("@vitejs/plugin-react")).href)
).default;

const development =
  mountaineer.mode === "development" ? mountaineer : undefined;
const developmentBase = development?.base;
const clientBuild =
  mountaineer.mode === "build_client" ? mountaineer : undefined;
const ssrBuild = mountaineer.mode === "build_ssr" ? mountaineer : undefined;
const styleBuild =
  mountaineer.mode === "build_styles" ? mountaineer : undefined;
const backendSignal = development
  ? path.resolve(development.backend_signal)
  : undefined;
const entrypoints = clientBuild
  ? clientBuild.entrypoints
  : ssrBuild
    ? [ssrBuild.entrypoint]
    : [];
const styleEntries = Object.fromEntries(
  (styleBuild?.styles ?? []).map(({ name, path }) => [name, path]),
);

// Lists, for each page entry, the stylesheets that its components import,
// including those of the chunks it loads, so the server can link them in the
// page's head.
const pageStyles = {
  name: "mountaineer:page-styles",
  generateBundle(_, bundle) {
    const chunks = Object.values(bundle).filter((item) => item.type === "chunk");
    const byFile = new Map(chunks.map((chunk) => [chunk.fileName, chunk]));
    const styles = {};
    for (const entry of chunks.filter((chunk) => chunk.isEntry)) {
      const css = new Set();
      const seen = new Set();
      const visit = (chunk) => {
        if (!chunk || seen.has(chunk.fileName)) return;
        seen.add(chunk.fileName);
        // Shared chunks first, so their styles come before the page's own.
        for (const imported of chunk.imports) visit(byFile.get(imported));
        for (const file of chunk.viteMetadata?.importedCss ?? []) css.add(file);
      };
      visit(entry);
      styles[entry.fileName] = [...css];
    }
    this.emitFile({
      type: "asset",
      fileName: "mountaineer-styles.json",
      source: JSON.stringify(styles),
    });
  },
};

export default defineConfig({
  root: mountaineer.frontend_root,
  appType: "custom",
  base: developmentBase ?? "./",
  clearScreen: false,
  resolve: {
    alias: [
      "react",
      "react/jsx-runtime",
      "react/jsx-dev-runtime",
      "react-dom",
      "react-dom/client",
      "react-dom/server.edge",
    ].map((source) => ({
      find: new RegExp(`^${source.replaceAll(".", "\\.")}$`),
      replacement: resolveRuntime(source),
    })),
    tsconfigPaths: true,
  },
  // The router (a virtual module the dependency scan can't read) imports these.
  // Pre-bundling them together up front keeps the optimizer from discovering
  // one at runtime and re-bundling React into chunks that no longer match the
  // ones already loaded.
  optimizeDeps: development
    ? {
        include: [
          "react",
          "react-dom",
          "react-dom/client",
          "react/jsx-runtime",
          "react/jsx-dev-runtime",
        ],
      }
    : undefined,
  define: ssrBuild
    ? {
        "process.env.NODE_ENV": JSON.stringify(ssrBuild.environment),
        "process.env.SSR_RENDERING": "true",
        "process.env.LIVE_RELOAD_PORT": "0",
        global: "globalThis",
      }
    : clientBuild
      ? {
          "process.env.NODE_ENV": JSON.stringify("production"),
          "process.env.SSR_RENDERING": "false",
          "process.env.LIVE_RELOAD_PORT": "0",
        }
      : undefined,
  plugins: [
    mountaineerEntrypoints(
      entrypoints,
      ssrBuild ? "ssr" : "client",
      mountaineer.frontend_root,
    ),
    react(),
    ...(clientBuild ? [pageStyles] : []),
    ...(development
      ? [
          {
            name: "mountaineer:development",
            configureServer(server) {
              server.middlewares.use(
                `${developmentBase}@mountaineer/client`,
                (request, response) => {
                  const params = new URL(
                    request.url ?? "",
                    "http://mountaineer",
                  ).searchParams;
                  const views = params
                    .getAll("view")
                    .map(
                      (view) =>
                        `${developmentBase}@fs/${view.replaceAll("\\", "/")}`,
                    );
                  const styles = params
                    .getAll("style")
                    .map(
                      (style) =>
                        `${developmentBase}@fs/${style.replaceAll("\\", "/")}`,
                    );
                  if (views.length === 0) {
                    response.statusCode = 400;
                    response.end("Missing Mountaineer view");
                    return;
                  }

                  response.setHeader("Content-Type", "text/javascript");
                  response.end(
                    developmentClientSource(
                      views,
                      styles,
                      developmentBase,
                      mountaineer.frontend_root,
                    ),
                  );
                },
              );

              server.watcher.add(backendSignal);
              server.watcher.on("change", (changedPath) => {
                if (path.resolve(changedPath) === backendSignal) {
                  for (const environment of Object.values(
                    server.environments,
                  )) {
                    environment.moduleGraph.invalidateAll();
                  }
                  server.ws.send({ type: "full-reload" });
                }
              });
            },
          },
        ]
      : []),
  ],
  server: development
    ? {
        host: "127.0.0.1",
        port: development.port,
        strictPort: true,
        watch: {
          ignored: ["**/.mountaineer/**", "**/.mountaineer-vite/**"],
        },
      }
    : undefined,
  ssr: ssrBuild
    ? {
        target: "webworker",
        noExternal: true,
        resolve: {
          // Server rendering runs in bare V8: no DOM and no Node APIs. Pick
          // the builds packages publish for such runtimes, never their
          // browser builds, which may touch `document` while they load.
          conditions: [
            "worker",
            "workerd",
            "edge-light",
            "module",
            "development|production",
          ],
        },
      }
    : undefined,
  build: clientBuild
    ? {
        outDir: clientBuild.output_dir,
        emptyOutDir: true,
        copyPublicDir: false,
        cssCodeSplit: true,
        minify: clientBuild.minify,
        sourcemap: "hidden",
        rolldownOptions: {
          input: entrypointInputs(clientBuild.entrypoints),
          // The client router reads each page bundle's exported components
          // when it navigates to that page, so entry exports must survive.
          preserveEntrySignatures: "exports-only",
          output: {
            entryFileNames: "[name].js",
            chunkFileNames: "[name]-[hash].js",
            assetFileNames: "[name]-[hash][extname]",
          },
        },
      }
    : ssrBuild
      ? {
          ssr: true,
          outDir: ssrBuild.output_dir,
          emptyOutDir: ssrBuild.empty_output,
          copyPublicDir: false,
          minify: ssrBuild.minify,
          sourcemap: "hidden",
          rolldownOptions: {
            input: entrypointInputs([ssrBuild.entrypoint]),
            output: {
              format: "iife",
              name: "SSR",
              inlineDynamicImports: true,
              entryFileNames: "[name].js",
            },
          },
        }
      : styleBuild
        ? {
            outDir: styleBuild.output_dir,
            emptyOutDir: false,
            copyPublicDir: false,
            cssCodeSplit: true,
            minify: styleBuild.minify,
            rolldownOptions: {
              input: styleEntries,
              output: {
                assetFileNames: "[name][extname]",
              },
            },
          }
        : undefined,
});
