/*
 * Hooks for the current page's location, automatically copied to each
 * component project during schema generation.
 *
 * The server sends the location with every page's render data, so these hooks
 * return the same values during server rendering, hydration and each client
 * navigation. They update in the same render that shows the next page.
 */
import { useMemo, useSyncExternalStore } from "react";

export interface PageLocation {
  // The page's path, like "/goals/42/workspace".
  pathname: string;
  // The query string with its leading "?", or "" when there is none.
  search: string;
  // The query string, parsed.
  searchParams: QueryParams;
  // The URL pattern of the page's controller, like "/goals/{id}/workspace".
  route: string;
  // Path parameters matched from that pattern, like { id: "42" }.
  params: Record<string, string>;
}

interface LocationPayload {
  pathname: string;
  search: string;
  route: string;
  params: Record<string, string>;
}

const LOCATION_KEY = "$location";
const SERVER_DATA_EVENT = "mountaineer:server-data";
const PENDING_EVENT = "mountaineer:navigate-pending";

const NO_LOCATION: LocationPayload = {
  pathname: "",
  search: "",
  route: "",
  params: {},
};

/*
 * A read-only view of a query string. URLSearchParams isn't available to the
 * server renderer, so this parses the string itself and behaves the same on
 * both sides.
 */
export class QueryParams {
  private readonly pairs: [string, string][];

  constructor(search: string) {
    const query = search.startsWith("?") ? search.slice(1) : search;
    this.pairs = query
      .split("&")
      .filter((part) => part.length > 0)
      .map((part) => {
        const index = part.indexOf("=");
        const key = index === -1 ? part : part.slice(0, index);
        const value = index === -1 ? "" : part.slice(index + 1);
        return [decodeComponent(key), decodeComponent(value)];
      });
  }

  get(name: string): string | null {
    const pair = this.pairs.find(([key]) => key === name);
    return pair ? pair[1] : null;
  }

  getAll(name: string): string[] {
    return this.pairs.filter(([key]) => key === name).map(([, value]) => value);
  }

  has(name: string): boolean {
    return this.pairs.some(([key]) => key === name);
  }

  keys(): string[] {
    return Array.from(new Set(this.pairs.map(([key]) => key)));
  }

  entries(): [string, string][] {
    return this.pairs.map(([key, value]) => [key, value]);
  }

  toString(): string {
    return this.pairs
      .map(
        ([key, value]) =>
          `${encodeURIComponent(key)}=${encodeURIComponent(value)}`,
      )
      .join("&");
  }
}

const decodeComponent = (value: string) => {
  try {
    return decodeURIComponent(value.replace(/\+/g, " "));
  } catch {
    return value;
  }
};

const serverData = (): Record<string, unknown> | undefined =>
  // The browser keeps SERVER_DATA on window, which the router replaces on
  // each navigation. The server renderer only has the bare global.
  typeof window !== "undefined"
    ? (window as any).SERVER_DATA
    : (globalThis as any).SERVER_DATA;

const readLocation = (): LocationPayload =>
  (serverData()?.[LOCATION_KEY] as LocationPayload | undefined) ?? NO_LOCATION;

const listenTo = (event: string) => (onChange: () => void) => {
  if (typeof window === "undefined") {
    return () => {};
  }
  window.addEventListener(event, onChange);
  return () => window.removeEventListener(event, onChange);
};

const subscribeLocation = listenTo(SERVER_DATA_EVENT);
const subscribePending = listenTo(PENDING_EVENT);

const readPending = (): boolean =>
  typeof window !== "undefined" &&
  Boolean((window as any).__MOUNTAINEER_ROUTER__?.pending);

export const useLocation = (): PageLocation => {
  const location = useSyncExternalStore(
    subscribeLocation,
    readLocation,
    readLocation,
  );
  return useMemo(
    () => ({ ...location, searchParams: new QueryParams(location.search) }),
    [location],
  );
};

export const useNavigationPending = (): boolean =>
  // Pages always render as idle on the server and during hydration.
  useSyncExternalStore(subscribePending, readPending, () => false);
