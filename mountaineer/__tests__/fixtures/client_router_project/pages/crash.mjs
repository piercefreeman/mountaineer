import { mount, getRouter } from "../router/index.mjs";
import { Layout, Crash } from "../components.mjs";

export const components = [Layout, Crash];
mount(components);
export const router = getRouter();
