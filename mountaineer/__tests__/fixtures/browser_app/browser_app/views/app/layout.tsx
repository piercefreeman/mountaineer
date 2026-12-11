import React, { ReactNode, useEffect, useState } from "react";
import {
  linkGenerator,
  navigate,
  useLocation,
  useNavigationPending,
} from "@/.mountaineer";
import { useServer } from "./.mountaineer";

export default function RootLayout({ children }: { children: ReactNode }) {
  const serverState = useServer();
  const { pathname, search } = useLocation();
  const pending = useNavigationPending();
  // Plain component state: a new document would reset it.
  const [note, setNote] = useState("");

  useEffect(() => {
    // Tests wait for this before interacting with the page.
    document.documentElement.dataset.hydrated = "true";
  }, []);

  return (
    <div>
      <header>
        <span id="app-name">{serverState.app_name}</span>
        <a id="nav-home" href={linkGenerator.homeController()}>
          Home
        </a>
        <a id="nav-item-1" href={linkGenerator.itemController({ item_id: 1 })}>
          Item 1
        </a>
        <a id="nav-item-2" href={linkGenerator.itemController({ item_id: 2 })}>
          Item 2
        </a>
        <input
          id="layout-note"
          value={note}
          onChange={(event) => setNote(event.target.value)}
        />
        <span id="location">{pathname + search}</span>
        <span id="pending">{String(pending)}</span>
      </header>
      <nav data-mountaineer-reload>
        <a id="reload-item-2" href={linkGenerator.itemController({ item_id: 2 })}>
          Item 2, new document
        </a>
        <div data-mountaineer-reload="false">
          <a id="routed-item-3" href={linkGenerator.itemController({ item_id: 3 })}>
            Item 3, routed
          </a>
        </div>
      </nav>
      <button
        id="navigate-reload"
        onClick={() =>
          navigate(linkGenerator.itemController({ item_id: 4 }), { reload: true })
        }
      >
        Item 4, new document from code
      </button>
      <main>{children}</main>
    </div>
  );
}
