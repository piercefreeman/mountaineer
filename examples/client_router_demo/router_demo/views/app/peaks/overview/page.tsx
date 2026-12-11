import React from "react";
import { formatMeters } from "../../format";
import { useServer } from "./.mountaineer";

const PeaksOverview = () => {
  const serverState = useServer();

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-3xl font-bold tracking-tight">Peaks</h1>
        <p className="mt-2 text-stone-600">
          Pick one from the list or the cards. The list on the left is a nested
          layout: it stays put, with whatever you typed into its filter.
        </p>
      </div>
      <div className="grid grid-cols-2 gap-4">
        <div className="rounded-xl border border-stone-200 bg-white p-4">
          <p className="text-xs text-stone-500">Highest</p>
          <a
            href={serverState.linkGenerator.peakController({ slug: serverState.highest.slug })}
            className="mt-1 block text-xl font-semibold hover:underline"
          >
            {serverState.highest.name}
          </a>
        </div>
        <div className="rounded-xl border border-stone-200 bg-white p-4">
          <p className="text-xs text-stone-500">Combined elevation</p>
          <p className="mt-1 font-mono text-xl">
            {formatMeters(serverState.total_elevation_m)} m
          </p>
        </div>
      </div>
    </div>
  );
};

export default PeaksOverview;
