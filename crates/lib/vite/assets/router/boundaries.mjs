import React from "react";
import { getRouter } from "./instance.mjs";

const ERROR_BOUNDARY = Symbol.for("mountaineer.errorBoundary");
const errorBoundaries = new WeakMap();

/*
 * Wraps an error.tsx component in an error boundary. Page entries call this
 * for every error.tsx that covers them; the same file always gets the same
 * boundary, so it stays mounted across pages like a layout does.
 */
export function errorBoundary(Fallback) {
  const existing = errorBoundaries.get(Fallback);
  if (existing) return existing;

  class Boundary extends React.Component {
    constructor(props) {
      super(props);
      this.state = { error: null, resetKey: props.resetKey };
      this.reset = () => this.setState({ error: null });
      // Fetches the page's render data again before rendering it, for errors
      // caused by data that may since have changed.
      this.retry = async () => {
        await getRouter()?.refresh();
        this.reset();
      };
    }

    static getDerivedStateFromError(error) {
      return { error };
    }

    static getDerivedStateFromProps(props, state) {
      // Moving to another page clears the error, as it would on a full load.
      return props.resetKey === state.resetKey
        ? null
        : { error: null, resetKey: props.resetKey };
    }

    render() {
      if (this.state.error === null) return this.props.children;
      return React.createElement(Fallback, {
        error: this.state.error,
        reset: this.reset,
        retry: this.retry,
      });
    }
  }
  Boundary.displayName = `ErrorBoundary(${Fallback.displayName || Fallback.name || "error"})`;
  Boundary[ERROR_BOUNDARY] = true;
  errorBoundaries.set(Fallback, Boundary);
  return Boundary;
}

export function isErrorBoundary(component) {
  return component[ERROR_BOUNDARY] === true;
}

/*
 * Catches what no error.tsx handled. A page that fails to render after a
 * client navigation is loaded again by the browser, so the server renders it
 * and the rest of the app comes back. Errors on the first render keep React's
 * default behavior: a full load is what just failed.
 */
export class NavigationErrorBoundary extends React.Component {
  constructor(props) {
    super(props);
    this.state = { error: null };
  }

  static getDerivedStateFromError(error) {
    return { error };
  }

  componentDidCatch(error) {
    if (this.props.navigated) {
      console.error("Mountaineer page failed to render, reloading it", error);
      location.reload();
    }
  }

  render() {
    if (this.state.error === null) return this.props.children;
    if (!this.props.navigated) throw this.state.error;
    return null;
  }
}
