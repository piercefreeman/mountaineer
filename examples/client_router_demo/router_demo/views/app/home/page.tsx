import React from "react";
import { linkGenerator } from "@/.mountaineer";
import { useServer } from "./.mountaineer";

const STEPS: { title: string; body: string; href?: string }[] = [
  {
    title: "Type something into Scratch notes",
    body: "It's plain React state in the root layout. A full page load would wipe it.",
  },
  {
    title: "Open a peak",
    body: "The URL, title and content change, but “Document loaded at” doesn't and the counter goes up.",
    href: linkGenerator.peakController({ slug: "everest" }),
  },
  {
    title: "Hover “Next”, then click it",
    body: "The page's render() waits 400 ms. Prefetching hides that wait; the no-prefetch button doesn't.",
  },
  {
    title: "Turn on view transitions",
    body: "Then click between peaks: the sidebar highlight, the nav pill and the hero morph into place.",
  },
  {
    title: "Press Back",
    body: "Back and Forward use the router too, and restore where you'd scrolled to.",
  },
  {
    title: "Try “Hard reload” or “Log out”",
    body: "One opts out with data-mountaineer-reload, the other isn't a page at all. Both load a new document and reset everything.",
  },
];

const Home = () => {
  const serverState = useServer();

  return (
    <div className="space-y-8">
      <div>
        <p className="text-sm font-semibold uppercase tracking-widest text-emerald-700">
          Mountaineer client router
        </p>
        <h1 className="mt-2 text-4xl font-bold tracking-tight">
          Pages change. The app around them doesn't reload.
        </h1>
        <p className="mt-4 max-w-2xl text-lg text-stone-600">
          Every link here is a plain <code>&lt;a href&gt;</code>. The router
          fetches the next page's server data as JSON, keeps every layout the
          two pages share mounted, and swaps in only what's different. The
          panel on the right shows it happening.
        </p>
      </div>

      <ol className="space-y-3">
        {STEPS.map((step, index) => (
          <li
            key={step.title}
            className="flex gap-4 rounded-xl border border-stone-200 bg-white p-4"
          >
            <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-stone-900 text-sm font-semibold text-white">
              {index + 1}
            </span>
            <div>
              <p className="font-medium">
                {step.href ? (
                  <a href={step.href} className="text-emerald-700 hover:underline">
                    {step.title}
                  </a>
                ) : (
                  step.title
                )}
              </p>
              <p className="text-sm text-stone-600">{step.body}</p>
            </div>
          </li>
        ))}
      </ol>

      <a
        href={serverState.linkGenerator.peakController({ slug: serverState.first_peak })}
        className="inline-block rounded-lg bg-emerald-600 px-5 py-2.5 font-medium text-white hover:bg-emerald-700"
      >
        Browse {serverState.peak_count} peaks →
      </a>
    </div>
  );
};

export default Home;
