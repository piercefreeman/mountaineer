import React, { useEffect, useState } from "react";
import { formatMeters } from "../../format";
import { useServer } from "./.mountaineer";

const PeakPage = () => {
  const serverState = useServer();
  const { peak } = serverState;
  // Page-level state: each peak is a different pathname, so the page
  // remounts and this resets, while both layouts above it stay mounted.
  const [rating, setRating] = useState(0);
  const [mountedAt, setMountedAt] = useState("");
  const [broken, setBroken] = useState(false);
  if (broken) {
    throw new Error(`Simulated render error on ${peak.name}`);
  }

  useEffect(() => {
    setMountedAt(new Date().toLocaleTimeString());
  }, []);

  return (
    <article className="space-y-6">
      <div
        className="relative overflow-hidden rounded-2xl p-8 text-white"
        style={{
          viewTransitionName: "peak-hero",
          background: `linear-gradient(135deg, hsl(${peak.hue} 65% 45%), hsl(${(peak.hue + 40) % 360} 70% 25%))`,
        }}
      >
        <svg
          className="absolute bottom-0 right-0 h-32 w-80 opacity-25"
          viewBox="0 0 320 128"
          aria-hidden
        >
          <path d="M0 128 L90 40 L130 80 L200 10 L320 128 Z" fill="white" />
        </svg>
        <p className="text-sm uppercase tracking-widest text-white/70">
          {peak.range} · {peak.country}
        </p>
        <h1 className="mt-1 text-5xl font-bold tracking-tight">{peak.name}</h1>
        <p className="mt-3 font-mono text-2xl">
          {formatMeters(peak.elevation_m)} m
        </p>
      </div>

      <p className="text-lg text-stone-700">{peak.blurb}</p>

      <dl className="grid grid-cols-3 gap-4">
        {[
          ["First ascent", peak.first_ascent],
          ["Server render() wait", `${serverState.server_latency_ms} ms`],
          ["This page mounted at", mountedAt || "…"],
        ].map(([label, value]) => (
          <div
            key={label}
            className="rounded-xl border border-stone-200 bg-white p-4"
          >
            <dt className="text-xs text-stone-500">{label}</dt>
            <dd className="mt-1 font-mono">{value}</dd>
          </div>
        ))}
      </dl>

      <div className="rounded-xl border border-stone-200 bg-white p-4">
        <p className="text-sm text-stone-500">
          Your rating (page state, resets on the next peak):
        </p>
        <div className="mt-1 flex gap-1 text-2xl">
          {[1, 2, 3, 4, 5].map((star) => (
            <button
              key={star}
              onClick={() => setRating(star)}
              className={star <= rating ? "text-amber-400" : "text-stone-300"}
            >
              ★
            </button>
          ))}
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-3">
        <a
          href={serverState.linkGenerator.peakController({ slug: serverState.previous_slug })}
          className="rounded-lg border border-stone-300 bg-white px-4 py-2 text-sm font-medium hover:bg-stone-50"
        >
          ← Previous
        </a>
        <a
          href={serverState.linkGenerator.peakController({ slug: serverState.next_slug })}
          className="rounded-lg bg-stone-900 px-4 py-2 text-sm font-medium text-white hover:bg-stone-700"
        >
          Next (prefetched on hover) →
        </a>
        <button
          onClick={() => setBroken(true)}
          className="rounded-lg px-4 py-2 text-sm text-red-600 hover:bg-red-50"
        >
          Break this page
        </button>
        <a
          href={serverState.linkGenerator.peakController({ slug: serverState.next_slug })}
          data-mountaineer-prefetch="false"
          className="rounded-lg border border-dashed border-stone-400 px-4 py-2 text-sm text-stone-600 hover:bg-white"
        >
          Next, no prefetch →
        </a>
      </div>
      <p className="text-xs text-stone-500">
        Compare “Last navigation” in the sidebar after each Next button.
      </p>
    </article>
  );
};

export default PeakPage;
