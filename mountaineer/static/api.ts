/*
 * Common Typescript API for client<->server communication, automatically copied
 * to each component project during schema generation.
 */

// Type for values that can be converted to strings for URL parameters
export type UrlParamValue = string | number | boolean | Date | null | undefined;
export type UrlParamArray = Array<string | number | boolean | Date>;
export type UrlParam = UrlParamValue | UrlParamArray;

export class FetchErrorBase<T> extends Error {
  statusCode: number;
  body: T;

  constructor(statusCode: number, body: T) {
    const bodyString = typeof body === "string" ? body : JSON.stringify(body);
    super(`Error ${statusCode}: ${bodyString}`);

    this.statusCode = statusCode;
    this.body = body;
  }
}

interface FetchParams {
  method: string;
  url: string;
  path?: Record<string, UrlParamValue>;
  query?: Record<string, UrlParam>;
  headers?: Record<string, UrlParam>;
  errors?: Record<
    number,
    new (statusCode: number, body: any) => FetchErrorBase<any>
  >;
  body?: Record<string, any>;
  mediaType?: string;
  outputFormat?: "json" | "text" | "raw";
  eventStreamResponse?: boolean;
  signal?: AbortSignal;
}

export const convertToUrlString = (
  value: UrlParamValue | UrlParam,
): string | undefined => {
  /*
   * Helper function to convert various types to string for URL parameters
   */
  if (value === null || value === undefined) {
    return undefined;
  }

  if (value instanceof Date) {
    return value.toISOString();
  }

  return String(value);
};

export const processUrlParams = (
  params: Record<string, UrlParam>,
): ServerURLSearchParams => {
  /*
   * Helper function to process URL parameters
   */
  const searchParams = new ServerURLSearchParams();

  for (const [key, value] of Object.entries(params)) {
    if (value === null || value === undefined) {
      continue;
    }

    if (Array.isArray(value)) {
      // Handle array values
      value.forEach((item) => {
        const strValue = convertToUrlString(item);
        if (strValue !== undefined) {
          searchParams.append(key, strValue);
        }
      });
    } else {
      // Handle single values
      const strValue = convertToUrlString(value);
      if (strValue !== undefined) {
        searchParams.append(key, strValue);
      }
    }
  }

  return searchParams;
};

export const handleOutputFormat = async (
  response: Response,
  format?: "text" | "raw" | "json",
) => {
  if (format === "text") {
    return await response.text();
  } else if (format == "raw") {
    return response;
  } else {
    // Assume JSON if not specified
    return await response.json();
  }
};

export const __request = async (params: FetchParams) => {
  /*
   * Core function that handles all the logic for issuing actions to the server. Interally
   * this mostly wraps the fetch API, but adds some additional functionality to:
   * - Automatically handle JSON serialization and deserialization
   * - Handle dynamic URL parameter conventions
   * - Parse error responses and serialize them into exceptions
   */
  let contentType: string | undefined = params.mediaType || "application/json";
  let payloadBody: string | FormData | undefined = undefined;

  if (params.body) {
    if (contentType == "application/json") {
      payloadBody = JSON.stringify(params.body);
    } else if (contentType == "multipart/form-data") {
      payloadBody = new FormData();
      for (const [key, value] of Object.entries(params.body)) {
        payloadBody.append(key, value);
      }

      // Manually specifying multipart/form-data alongside the FormData requires
      // us to also send the boundary. We'd rather let the browser handle this.
      contentType = undefined;
    }
  }

  // Process URL and path parameters
  let url = new ServerURL(params.url);

  // Fill path parameters
  for (const [key, value] of Object.entries(params.path || {})) {
    const strValue = convertToUrlString(value);
    if (strValue === undefined) {
      throw new Error(`Missing required path parameter ${key}`);
    }
    url.pathname = decodeURIComponent(url.pathname).replace(
      `{${key}}`,
      strValue,
    );
  }

  // Process and append query parameters
  if (params.query) {
    const searchParams = processUrlParams(params.query);
    url.search = searchParams.toString();
  }

  // Fill headers
  const headers: Record<string, string> = {
    ...(contentType && { "Content-Type": contentType }),
  };

  if (params.headers) {
    for (const [key, value] of Object.entries(params.headers)) {
      const strValue = convertToUrlString(value);
      if (strValue !== undefined) {
        headers[key] = strValue;
      }
    }
  }

  try {
    const response = await fetch(url.toString(), {
      method: params.method,
      headers,
      body: payloadBody,
      signal: params.signal,
    });

    if (response.status >= 200 && response.status < 300) {
      if (params.eventStreamResponse) {
        if (!response.body) {
          throw new Error("Response body is undefined");
        }
        return handleStreamOutputFormat(response.body, params.outputFormat);
      }
      return await handleOutputFormat(response, params.outputFormat);
    } else {
      console.log("ERROR", response.status)

      // Try to handle according to our error map. By convention if we have an error
      // that's specified explicitly as an APIException type, the response payload
      // will be in JSON format.
      if (params.errors && params.errors[response.status]) {
        const errorClass = params.errors[response.status];
        throw new errorClass(
          response.status,
          await handleOutputFormat(response, "json"),
        );
      }

      // It's rare that we don't have typehinted context to a more specific exception, but it
      // can happen. Handle with a generic error.
      throw new FetchErrorBase<string>(
        response.status,
        await handleOutputFormat(response, "text"),
      );
    }
  } catch (e) {
    // If we've caught the FetchErrorBase, rethrow it
    if (e instanceof FetchErrorBase) {
      throw e;
    }

    // Otherwise we have an unhandled error, rethrow as a generic error
    const errorText = e instanceof Error ? e.toString() : "Unknown error";
    const errorStack = e instanceof Error ? e.stack : undefined;

    const error = new FetchErrorBase<any>(-1, errorText);
    error.stack = errorStack;
    throw error;
  }
};

const handleStreamOutputFormat = async (
  stream: ReadableStream<Uint8Array>,
  format?: string,
) => {
  /*
   * Unlike the typical implementation of EventSource (which only supports basic
   * GET and no custom headers), we'd rather piggyback on fetch() and iteratively parse
   * the response payload. We should implement reconnection logic in the future to
   * achieve parity with EventSource.
   */
  const reader = stream.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  return (async function* () {
    while (true) {
      const { done, value } = await reader.read();
      if (done) {
        // If there's any residual data in the buffer when the stream ends,
        // yield it as the last piece of data.
        if (buffer.length > 0) {
          yield format === "text" ? buffer : JSON.parse(buffer);
        }
        break;
      }

      // Decode the current chunk and add it to the buffer.
      const textChunk = decoder.decode(value, { stream: true });
      buffer += textChunk;

      // Check for new lines in the buffer, and yield each line as a separate piece of data.
      let newLineIndex: number;
      while ((newLineIndex = buffer.indexOf("\n")) !== -1) {
        // Extract the line including the new line character, and adjust the buffer.
        let line = buffer.slice(0, newLineIndex + 1);
        buffer = buffer.slice(newLineIndex + 1);

        // If the line starts with "data:", strip it and trim the line.
        if (line.startsWith("data:")) {
          line = line.replace(/^data:/, "").trim();
        }

        // Yield the line in the requested format.
        yield format === "text" ? line : JSON.parse(line);
      }
    }
  })();
};

type ApiFunctionReturnType<S, P> = {
  sideeffect: S;
  passthrough?: P;
};

export function applySideEffect<
  ARG extends any[],
  S,
  P,
  RE extends ApiFunctionReturnType<S, P>,
>(
  apiFunction: (...args: ARG) => Promise<RE>,
  setControllerState: (payload: S) => void,
): (...args: ARG) => Promise<RE> {
  /*
   * Executes an API server function, triggering any appropriate exceptions.
   * If the fetch succeeds, the sideeffect is applied to the controller state.
   */
  return async (...args: ARG) => {
    const result = await apiFunction(...args);
    setControllerState(result.sideeffect);
    return result;
  };
}

/*
 * Client-side navigation. Each page bundle shares one router that keeps the
 * React tree mounted across page changes: layouts that both pages render stay
 * mounted, and only the parts below them are swapped. Same-origin <a> clicks
 * go through it automatically; these helpers are for navigating from code, such
 * as after an exit animation finishes.
 */

export interface NavigateOptions {
  // Replace the current history entry instead of adding one.
  replace?: boolean;
  // Scroll to the top (or to the URL's #fragment) once the page renders.
  scroll?: boolean;
  // Run the swap inside document.startViewTransition, where supported.
  viewTransition?: boolean;
  // Load the page as a new document instead of rendering it in place.
  reload?: boolean;
}

export interface RouterOptions {
  // Use view transitions for every navigation, including link clicks.
  viewTransitions?: boolean;
  // Prefetch pages when a link is hovered or focused.
  prefetch?: boolean;
}

interface MountaineerRouter {
  navigate: (url: string, options?: NavigateOptions) => Promise<void>;
  prefetch: (url: string) => void;
  refresh: () => Promise<void>;
  configure: (options: RouterOptions) => void;
}

const SERVER_DATA_EVENT = "mountaineer:server-data";

const getRouter = (): MountaineerRouter | undefined =>
  typeof window === "undefined"
    ? undefined
    : (window as any).__MOUNTAINEER_ROUTER__;

// Only web URLs are followed: the browser runs a javascript: URL assigned to
// location as script, so a navigate() fed from user input, such as a ?next=
// parameter, would otherwise be a way to run code in the app.
const assertWebUrl = (url: string) => {
  let target: URL;
  try {
    target = new URL(url, window.location.href ?? "http://localhost/");
  } catch {
    throw new TypeError(`navigate() was given an invalid URL: ${url}`);
  }
  if (target.protocol !== "http:" && target.protocol !== "https:") {
    throw new TypeError(
      `navigate() only follows http and https URLs, not ${target.protocol}`,
    );
  }
};

export const navigate = async (
  url: string,
  options?: NavigateOptions,
): Promise<void> => {
  assertWebUrl(url);
  const router = getRouter();
  if (!router || options?.reload) {
    // Before hydration (or outside a Mountaineer page) fall back to a full load.
    if (options?.replace) {
      window.location.replace(url);
    } else {
      window.location.assign(url);
    }
    return;
  }
  await router.navigate(url, options);
};

export const prefetch = (url: string) => {
  getRouter()?.prefetch(url);
};

export const refresh = async (): Promise<void> => {
  /*
   * Fetches the current page's render data again and re-renders it in place,
   * keeping every mounted component and the scroll position.
   */
  const router = getRouter();
  if (!router) {
    window.location.reload();
    return;
  }
  await router.refresh();
};

export const configureRouter = (options: RouterOptions) => {
  /*
   * Safe to call at a module's top level: options set before the router starts
   * are picked up when it does.
   */
  if (typeof window === "undefined") {
    return;
  }
  const router = getRouter();
  if (router) {
    router.configure(options);
  } else {
    (window as any).__MOUNTAINEER_ROUTER_OPTIONS__ = {
      ...(window as any).__MOUNTAINEER_ROUTER_OPTIONS__,
      ...options,
    };
  }
};

export const subscribeServerData = <T>(
  key: string,
  listener: (value: T) => void,
): (() => void) => {
  /*
   * Notifies the listener when a navigation brings new render data for a
   * controller that stays mounted, like a layout shared by both pages.
   */
  if (typeof window === "undefined") {
    return () => {};
  }
  const handler = (event: Event) => {
    const data = (event as CustomEvent<Record<string, unknown>>).detail;
    if (data && key in data) {
      listener(data[key] as T);
    }
  };
  window.addEventListener(SERVER_DATA_EVENT, handler);
  return () => window.removeEventListener(SERVER_DATA_EVENT, handler);
};

interface GetLinkParams {
  rawUrl: string;
  queryParameters: Record<string, UrlParam>;
  pathParameters: Record<string, UrlParamValue>;
}

export const __getLink = (params: GetLinkParams) => {
  // Format the URL using the standard URL API
  const url = new ServerURL(params.rawUrl);

  // Fill path parameters
  for (const [key, value] of Object.entries(params.pathParameters)) {
    const strValue = convertToUrlString(value);
    if (strValue === undefined) {
      throw new Error(`Missing required path parameter ${key}`);
    }
    url.pathname = decodeURIComponent(url.pathname).replace(
      `{${key}}`,
      strValue,
    );
  }

  // Process query parameters
  if (params.queryParameters) {
    const searchParams = processUrlParams(params.queryParameters);
    url.search = searchParams.toString();
  }

  return decodeURIComponent(url.toString());
};

export class ServerURL {
  private _protocol: string = "";
  private _host: string = "";
  private _pathname: string = "";
  private _search: string = "";

  constructor(url: string, base?: string) {
    // Handle absolute URLs (those starting with a protocol)
    if (url.match(/^[a-zA-Z]+:\/\//)) {
      const [protocol, rest] = url.split("://");
      const [host, ...pathParts] = rest.split("/");
      this._protocol = protocol;
      this._host = host;
      this._pathname = "/" + pathParts.join("/");
      return;
    }

    // Split URL into pathname and search parts
    const [pathname, search] = url.split("?");

    // Handle base path
    if (base && !pathname.startsWith("/")) {
      const baseDir = base.endsWith("/") ? base : base + "/";
      this._pathname = this.normalizePath(baseDir + pathname);
    } else {
      this._pathname = this.normalizePath(pathname);
    }

    this._search = search ? `?${search}` : "";
  }

  private normalizePath(path: string): string {
    // Ensure path starts with /
    if (!path.startsWith("/")) {
      path = "/" + path;
    }

    // Split into segments and normalize
    const segments = path.split("/");
    const normalized: string[] = [];

    for (const segment of segments) {
      if (!segment || segment === ".") continue;
      if (segment === "..") {
        normalized.pop();
      } else {
        normalized.push(segment);
      }
    }

    return "/" + normalized.join("/");
  }

  get pathname(): string {
    return this._pathname;
  }

  set pathname(value: string) {
    this._pathname = this.normalizePath(value);
  }

  get search(): string {
    return this._search;
  }

  set search(value: string) {
    this._search = value ? (value.startsWith("?") ? value : `?${value}`) : "";
  }

  toString(): string {
    if (this._protocol && this._host) {
      return `${this._protocol}://${this._host}${this._pathname}${this._search}`;
    }
    return `${this._pathname}${this._search}`;
  }
}

export class ServerURLSearchParams {
  private params: Map<string, string[]>;

  constructor(init?: string | Record<string, string | string[]>) {
    this.params = new Map();

    if (!init) return;

    if (typeof init === "string") {
      // Handle string initialization
      const query = init.startsWith("?") ? init.slice(1) : init;
      for (const pair of query.split("&")) {
        if (!pair) continue;
        const [key, value] = pair.split("=").map(decodeURIComponent);
        this.append(key, value ?? "");
      }
    } else {
      // Handle object initialization
      for (const [key, value] of Object.entries(init)) {
        if (Array.isArray(value)) {
          for (const v of value) {
            this.append(key, v);
          }
        } else {
          this.append(key, value);
        }
      }
    }
  }

  append(key: string, value: string): void {
    const values = this.params.get(key) || [];
    values.push(String(value));
    this.params.set(key, values);
  }

  toString(): string {
    const pairs: string[] = [];
    for (const [key, values] of this.params) {
      for (const value of values) {
        pairs.push(`${encodeURIComponent(key)}=${encodeURIComponent(value)}`);
      }
    }
    return pairs.join("&");
  }
}
