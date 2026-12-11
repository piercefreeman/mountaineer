import React, { useState } from "react";
import "./item.css";
import { useServer } from "./.mountaineer";

export default function ItemPage() {
  const serverState = useServer();
  const [broken, setBroken] = useState(false);
  if (broken) {
    throw new Error(`item ${serverState.item_id} broke`);
  }
  return (
    <div>
      <h1 id="item-title" className="item-title">
        Item {serverState.item_id}
      </h1>
      <button id="break" onClick={() => setBroken(true)}>
        Break
      </button>
    </div>
  );
}
