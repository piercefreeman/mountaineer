import React, { ReactNode, useState } from "react";
import { useLocation } from "@/.mountaineer";
import { useServer } from "./.mountaineer";

const PeaksLayout = ({ children }: { children: ReactNode }) => {
  const serverState = useServer();
  // The page's path params, e.g. { slug: "k2" } on /peaks/{slug}.
  const activeSlug = useLocation().params.slug ?? null;
  // Local state in a nested layout: it survives moving between peaks, and
  // resets only when you leave /peaks and this layout unmounts.
  const [filter, setFilter] = useState("");

  const peaks = serverState.peaks.filter((peak) =>
    `${peak.name} ${peak.range} ${peak.country}`
      .toLowerCase()
      .includes(filter.toLowerCase()),
  );

  return (
    <div className="grid gap-6 md:grid-cols-[220px_1fr]">
      <div className="space-y-3">
        <a
          href={serverState.linkGenerator.peaksOverviewController()}
          className={`block text-xs font-semibold uppercase tracking-wider ${activeSlug === null ? "text-emerald-700" : "text-stone-400 hover:text-stone-700"}`}
        >
          All peaks
        </a>
        <input
          className="w-full rounded-lg border border-stone-200 bg-white px-3 py-1.5 text-sm focus:outline-emerald-500"
          placeholder="Filter peaks…"
          value={filter}
          onChange={(event) => setFilter(event.target.value)}
        />
        <ul className="space-y-0.5">
          {peaks.map((peak) => {
            const active = peak.slug === activeSlug;
            return (
              <li key={peak.slug}>
                <a
                  href={serverState.linkGenerator.peakController({ slug: peak.slug })}
                  className="relative flex items-center gap-2 rounded-lg px-3 py-1.5 text-sm"
                >
                  {active && (
                    <span
                      className="absolute inset-0 rounded-lg bg-white shadow-sm ring-1 ring-stone-200"
                      style={{ viewTransitionName: "peak-active" }}
                    />
                  )}
                  {/* Its own transition layer, drawn above the moving
                      highlight (see main.css). */}
                  <span
                    className="relative flex flex-1 items-center gap-2"
                    style={{
                      viewTransitionName: `peak-row-${peak.slug}`,
                      viewTransitionClass: "label",
                    }}
                  >
                    <span
                      className="h-2.5 w-2.5 rounded-full"
                      style={{ background: `hsl(${peak.hue} 70% 50%)` }}
                    />
                    <span
                      className={active ? "font-semibold" : "text-stone-600"}
                    >
                      {peak.name}
                    </span>
                    <span className="ml-auto font-mono text-xs text-stone-400">
                      {peak.elevation_m}
                    </span>
                  </span>
                </a>
              </li>
            );
          })}
          {peaks.length === 0 && (
            <li className="px-3 py-1.5 text-sm text-stone-400">No match</li>
          )}
        </ul>
        <p className="px-1 text-xs text-stone-400">
          Nested layout: the filter survives moving between peaks.
        </p>
      </div>
      <div>{children}</div>
    </div>
  );
};

export default PeaksLayout;
