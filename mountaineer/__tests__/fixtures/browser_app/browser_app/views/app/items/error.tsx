import React from "react";

export default function ItemsError({
  error,
  reset,
  retry,
}: {
  error: unknown;
  reset: () => void;
  retry: () => Promise<void>;
}) {
  return (
    <div id="item-error">
      <p id="item-error-message">
        {error instanceof Error ? error.message : String(error)}
      </p>
      <button id="error-reset" onClick={reset}>
        Try again
      </button>
      <button id="error-retry" onClick={retry}>
        Fetch again
      </button>
    </div>
  );
}
