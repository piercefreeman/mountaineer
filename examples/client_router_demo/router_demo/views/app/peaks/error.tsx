import React from "react";

// Catches render errors from any /peaks page. The peaks layout above it, and
// the root layout above that, keep rendering around it.
export default function PeaksError({
  error,
  reset,
  retry,
}: {
  error: unknown;
  reset: () => void;
  retry: () => Promise<void>;
}) {
  return (
    <div className="rounded-2xl border border-red-200 bg-red-50 p-6">
      <p className="text-xs font-semibold uppercase tracking-wider text-red-500">
        app/peaks/error.tsx
      </p>
      <h2 className="mt-1 text-xl font-semibold text-red-900">
        This peak failed to render
      </h2>
      <p className="mt-2 font-mono text-sm text-red-800">
        {error instanceof Error ? error.message : String(error)}
      </p>
      <p className="mt-3 text-sm text-red-800">
        Only this page is replaced: the peak list and the sidebar are still
        mounted, with their state.
      </p>
      <div className="mt-4 flex gap-2">
        <button
          onClick={reset}
          className="rounded-lg bg-red-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-red-700"
        >
          Try again
        </button>
        <button
          onClick={retry}
          className="rounded-lg border border-red-300 px-3 py-1.5 text-sm font-medium text-red-800 hover:bg-red-100"
        >
          Reload this page's data
        </button>
      </div>
    </div>
  );
}
