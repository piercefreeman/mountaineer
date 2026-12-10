// Mirrors the client entry Mountaineer generates for a page.
import { mount, getRouter } from "../router/index.mjs";
import { Layout, Home } from "../components.mjs";

export const components = [Layout, Home];
mount(components);
export const router = getRouter();
