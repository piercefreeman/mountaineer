import React, { ReactNode, useEffect, useState } from "react";
import { useServer } from "./.mountaineer";

export default function ItemsLayout({ children }: { children: ReactNode }) {
  const serverState = useServer();
  const [filter, setFilter] = useState("");

  useEffect(() => {
    const counts = window as unknown as { itemsLayoutMounts?: number };
    counts.itemsLayoutMounts = (counts.itemsLayoutMounts ?? 0) + 1;
  }, []);

  return (
    <section>
      <span id="item-count">{serverState.item_count} items</span>
      <input
        id="items-filter"
        value={filter}
        onChange={(event) => setFilter(event.target.value)}
      />
      {children}
    </section>
  );
}
