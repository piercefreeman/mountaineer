import { mount, getRouter } from "../router/index.mjs";
import { Layout, Detail } from "../components.mjs";

export const components = [Layout, Detail];
mount(components);
export const router = getRouter();
