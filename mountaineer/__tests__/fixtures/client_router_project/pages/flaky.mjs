import { mount, getRouter, errorBoundary } from "../router/index.mjs";
import { Layout, ErrorView, Flaky } from "../components.mjs";

// As generated for a page whose folder has an error.tsx.
export const components = [Layout, errorBoundary(ErrorView), Flaky];
mount(components);
export const router = getRouter();
