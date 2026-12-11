import React, { useState } from "react";
import { navigate } from "@/.mountaineer";
import { useServer } from "./.mountaineer";

const JournalPage = () => {
  const serverState = useServer();
  // The season filter only changes the query string, so this page stays
  // mounted and the draft below survives switching filters.
  const [draft, setDraft] = useState("");
  const [leaving, setLeaving] = useState(false);

  const randomPeak = async () => {
    const entries = serverState.entries;
    const pick = entries[Math.floor(Math.random() * entries.length)];
    setLeaving(true);
    // The current page stays on screen until navigate() is called, so an
    // exit animation can finish first.
    await new Promise((resolve) => setTimeout(resolve, 300));
    await navigate(serverState.linkGenerator.peakController({ slug: pick.peak_slug }));
  };

  const chip = (label: string, season: string | null) => {
    const active = serverState.season === season;
    return (
      <a
        key={label}
        href={serverState.linkGenerator.journalController({ season })}
        data-mountaineer-replace
        className={`rounded-full px-3 py-1 text-sm ${active ? "bg-stone-900 text-white" : "bg-white text-stone-600 ring-1 ring-stone-200 hover:bg-stone-50"}`}
      >
        {label}
      </a>
    );
  };

  return (
    <div className={`space-y-6 ${leaving ? "leaving" : ""}`}>
      <div>
        <h1 className="text-3xl font-bold tracking-tight">Journal</h1>
        <p className="mt-2 text-stone-600">
          The filters below change only the query string, so this page isn't
          remounted: type a draft, then switch seasons. They also use{" "}
          <code>data-mountaineer-replace</code>, so they don't add history
          entries.
        </p>
      </div>

      <div className="flex flex-wrap gap-2">
        {chip("All", null)}
        {serverState.seasons.map((season) => chip(season, season))}
      </div>

      <ul className="space-y-2">
        {serverState.entries.map((entry) => (
          <li
            key={`${entry.peak_slug}-${entry.note}`}
            className="rounded-xl border border-stone-200 bg-white p-4"
          >
            <div className="flex items-baseline justify-between">
              <a
                href={serverState.linkGenerator.peakController({ slug: entry.peak_slug })}
                className="font-medium hover:underline"
              >
                {entry.peak_name}
              </a>
              <span className="text-xs uppercase tracking-wider text-stone-400">
                {entry.season}
              </span>
            </div>
            <p className="mt-1 text-sm text-stone-600">{entry.note}</p>
          </li>
        ))}
      </ul>

      <textarea
        className="h-20 w-full resize-none rounded-xl border border-stone-200 p-3 text-sm focus:outline-emerald-500"
        placeholder="Draft a journal entry (page state)…"
        value={draft}
        onChange={(event) => setDraft(event.target.value)}
      />

      <button
        onClick={randomPeak}
        className="rounded-lg bg-stone-900 px-4 py-2 text-sm font-medium text-white hover:bg-stone-700"
      >
        Fade out, then navigate() to a random peak
      </button>
    </div>
  );
};

export default JournalPage;
