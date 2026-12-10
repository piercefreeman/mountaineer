/*
 * Rendering a component only in the browser, automatically copied to each
 * component project during schema generation.
 */
import React, {
  ComponentType,
  ReactNode,
  Suspense,
  lazy,
  useEffect,
  useState,
} from "react";

type Loaded<P> = { default: ComponentType<P> } | ComponentType<P>;

export interface ClientOnlyOptions {
  // Rendered on the server, and in the browser until the component loads.
  fallback?: ReactNode;
}

/*
 * Wraps a component that can't render on the server, like one built on a
 * library that reads `window` while it loads. Pass a function that imports it:
 *
 *   const Map = clientOnly(() => import("./Map"), { fallback: <Spinner /> });
 *
 * The server renders the fallback and never imports the module. In the
 * browser the module starts loading as soon as this call runs, and the
 * component replaces the fallback once the page has hydrated. This is
 * Mountaineer's version of Next.js's `dynamic(..., { ssr: false })`.
 */
export function clientOnly<P extends object>(
  load: () => Promise<Loaded<P>>,
  options: ClientOnlyOptions = {},
): ComponentType<P> {
  const fallback = options.fallback ?? null;
  let pending: Promise<{ default: ComponentType<P> }> | null = null;
  const loadComponent = () => {
    pending ??= load().then((module) =>
      "default" in module ? module : { default: module },
    );
    return pending;
  };
  if (typeof window !== "undefined") {
    // Start fetching right away, so the component is usually ready by the time
    // the page mounts.
    loadComponent().catch(() => {});
  }
  const Lazy = lazy(loadComponent);

  const ClientOnly = (props: P) => {
    // The first render matches the server's: the fallback. The component
    // takes over after hydration.
    const [mounted, setMounted] = useState(false);
    useEffect(() => setMounted(true), []);
    if (!mounted) {
      return React.createElement(React.Fragment, null, fallback);
    }
    return React.createElement(
      Suspense,
      { fallback },
      React.createElement(Lazy as ComponentType<P>, props),
    );
  };
  ClientOnly.displayName = "ClientOnly";
  return ClientOnly;
}
