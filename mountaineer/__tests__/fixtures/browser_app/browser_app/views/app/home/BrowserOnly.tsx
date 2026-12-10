import React from "react";

// Reads `window` while the module loads, so it can't run on the server.
const viewportWidth = window.innerWidth;

export default function BrowserOnly() {
  return (
    <p id="browser-only">browser-only:{viewportWidth > 0 ? "measured" : "empty"}</p>
  );
}
