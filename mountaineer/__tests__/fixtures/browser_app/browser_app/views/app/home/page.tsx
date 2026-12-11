import React from "react";
import { clientOnly } from "@/.mountaineer";
import Counter from "./Counter";
import { useServer } from "./.mountaineer";

const BrowserOnly = clientOnly(() => import("./BrowserOnly"), {
  fallback: <p id="browser-only-fallback">loading browser-only</p>,
});

export default function HomePage() {
  const serverState = useServer();
  return (
    <div>
      <h1 id="home-title">home {serverState.greeting}</h1>
      <Counter />
      <BrowserOnly />
    </div>
  );
}
