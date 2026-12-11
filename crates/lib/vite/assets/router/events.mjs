// Events the router dispatches on window. The generated client listens for
// SERVER_DATA_EVENT and PENDING_EVENT to update useServer() and the location
// hooks; the rest are for application code.
export const SERVER_DATA_EVENT = "mountaineer:server-data";
export const PENDING_EVENT = "mountaineer:navigate-pending";
export const NAVIGATE_START_EVENT = "mountaineer:navigate-start";
export const NAVIGATE_END_EVENT = "mountaineer:navigate-end";

export function emit(name, detail) {
  window.dispatchEvent(new CustomEvent(name, { detail }));
}
