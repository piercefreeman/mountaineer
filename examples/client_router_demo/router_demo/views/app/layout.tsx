import React, { ReactNode, useEffect, useState } from "react";
import {
  configureRouter,
  linkGenerator,
  useLocation,
  useNavigationPending,
} from "@/.mountaineer";
import { useServer } from "./.mountaineer";

const NAV = [
  { label: "Home", href: linkGenerator.homeController() },
  { label: "Peaks", href: linkGenerator.peaksOverviewController() },
  { label: "Journal", href: linkGenerator.journalController({}) },
];

const isActive = (href: string, path: string) =>
  href === "/" ? path === "/" : path === href || path.startsWith(`${href}/`);

// Counts what the router does. Everything here lives in component state, so
// it would reset to zero if the browser loaded a new document.
const useRouterStats = () => {
  const [documentLoadedAt, setDocumentLoadedAt] = useState("…");
  const [navigations, setNavigations] = useState(0);
  const [lastMs, setLastMs] = useState<number | null>(null);
  const [mountedSeconds, setMountedSeconds] = useState(0);

  useEffect(() => {
    setDocumentLoadedAt(
      new Date(performance.timeOrigin).toLocaleTimeString(),
    );
    const mountedAt = Date.now();
    const timer = setInterval(
      () => setMountedSeconds(Math.floor((Date.now() - mountedAt) / 1000)),
      1000,
    );

    let startedAt = 0;
    const onStart = () => {
      startedAt = performance.now();
    };
    const onEnd = () => {
      setNavigations((count) => count + 1);
      setLastMs(Math.round(performance.now() - startedAt));
    };
    window.addEventListener("mountaineer:navigate-start", onStart);
    window.addEventListener("mountaineer:navigate-end", onEnd);
    return () => {
      clearInterval(timer);
      window.removeEventListener("mountaineer:navigate-start", onStart);
      window.removeEventListener("mountaineer:navigate-end", onEnd);
    };
  }, []);

  return { documentLoadedAt, navigations, lastMs, mountedSeconds };
};

const Stat = ({
  label,
  children,
  flashKey,
}: {
  label: string;
  children: ReactNode;
  flashKey?: string | number;
}) => (
  <div className="flex items-baseline justify-between gap-4 py-1.5">
    <dt className="text-sm text-stone-500">{label}</dt>
    <dd
      key={flashKey}
      className={`rounded px-1 font-mono text-sm tabular-nums ${flashKey !== undefined ? "flash" : ""}`}
    >
      {children}
    </dd>
  </div>
);

const Toggle = ({
  label,
  hint,
  checked,
  onChange,
}: {
  label: string;
  hint: string;
  checked: boolean;
  onChange: (value: boolean) => void;
}) => (
  <label className="flex cursor-pointer items-start gap-3 py-1.5">
    <input
      type="checkbox"
      className="mt-1 h-4 w-4 accent-emerald-600"
      checked={checked}
      onChange={(event) => onChange(event.target.checked)}
    />
    <span>
      <span className="block text-sm font-medium">{label}</span>
      <span className="block text-xs text-stone-500">{hint}</span>
    </span>
  </label>
);

const Layout = ({ children }: { children: ReactNode }) => {
  const serverState = useServer();
  const stats = useRouterStats();
  const { pathname, route, params } = useLocation();
  const pending = useNavigationPending();
  const [notes, setNotes] = useState("");
  const [viewTransitions, setViewTransitions] = useState(false);
  const [prefetch, setPrefetch] = useState(true);

  // Saved so a full page load (Hard reload, Log out) keeps the options.
  const setOption = (name: "viewTransitions" | "prefetch", value: boolean) => {
    (name === "viewTransitions" ? setViewTransitions : setPrefetch)(value);
    configureRouter({ [name]: value });
    localStorage.setItem(`basecamp:${name}`, String(value));
  };

  useEffect(() => {
    for (const name of ["viewTransitions", "prefetch"] as const) {
      const saved = localStorage.getItem(`basecamp:${name}`);
      if (saved !== null) setOption(name, saved === "true");
    }
  }, []);

  return (
    <div className="min-h-screen bg-stone-100 text-stone-900">
      {pending && (
        <div className="fixed inset-x-0 top-0 z-50 h-1 bg-emerald-500 progress" />
      )}

      <header className="border-b border-stone-200 bg-white">
        <div className="mx-auto flex max-w-6xl items-center gap-6 px-6 py-4">
          <a href={linkGenerator.homeController()} className="text-lg font-semibold tracking-tight">
            ⛰ Basecamp
          </a>
          <nav className="flex gap-1">
            {NAV.map((item) => {
              const active = isActive(item.href, pathname);
              return (
                <a
                  key={item.href}
                  href={item.href}
                  className="relative rounded-full px-4 py-1.5 text-sm font-medium"
                >
                  {active && (
                    <span
                      className="absolute inset-0 rounded-full bg-stone-900"
                      style={{ viewTransitionName: "nav-pill" }}
                    />
                  )}
                  {/* Its own transition layer, drawn above the moving pill
                      (see main.css), so the text never disappears under it. */}
                  <span
                    className={`relative ${active ? "text-white" : "text-stone-600"}`}
                    style={{
                      viewTransitionName: `nav-label-${item.label.toLowerCase()}`,
                      viewTransitionClass: "label",
                    }}
                  >
                    {item.label}
                  </span>
                </a>
              );
            })}
          </nav>
          <div className="ml-auto flex gap-4 text-sm text-stone-500">
            <a
              href={pathname}
              data-mountaineer-reload
              className="hover:text-stone-900"
              title="data-mountaineer-reload: the browser loads this one"
            >
              Hard reload ↻
            </a>
            <a
              href="/logout"
              className="hover:text-stone-900"
              title="A plain FastAPI route, never prefetched"
            >
              Log out
            </a>
          </div>
        </div>
      </header>

      <div className="mx-auto grid max-w-6xl gap-8 px-6 py-8 lg:grid-cols-[1fr_300px]">
        <main style={{ viewTransitionName: "page" }}>{children}</main>

        <aside className="space-y-4 lg:sticky lg:top-6 lg:self-start">
          <section className="rounded-xl border border-stone-200 bg-white p-4">
            <h2 className="mb-2 text-xs font-semibold uppercase tracking-wider text-stone-400">
              Root layout · still mounted?
            </h2>
            <dl className="divide-y divide-stone-100">
              <Stat label="Document loaded at">{stats.documentLoadedAt}</Stat>
              <Stat label="Client navigations" flashKey={stats.navigations}>
                {stats.navigations}
              </Stat>
              <Stat label="Layout mounted for">{stats.mountedSeconds}s</Stat>
              <Stat label="Last navigation">
                {stats.lastMs === null ? "—" : `${stats.lastMs} ms`}
              </Stat>
            </dl>
          </section>

          <section className="rounded-xl border border-stone-200 bg-white p-4">
            <h2 className="mb-2 text-xs font-semibold uppercase tracking-wider text-stone-400">
              Layout render data
            </h2>
            <p className="mb-2 text-xs text-stone-500">
              The layout's <code>render()</code> runs on every navigation and
              its new values reach this mounted component.
            </p>
            <dl className="divide-y divide-stone-100">
              <Stat label="render() ran at" flashKey={serverState.rendered_at}>
                {serverState.rendered_at}
              </Stat>
              <Stat label="render() calls">{serverState.render_count}</Stat>
            </dl>
            <div className="mt-3 flex items-center justify-between">
              <span className="text-sm">
                Summits logged:{" "}
                <span className="font-mono">{serverState.summits_logged}</span>
              </span>
              <button
                className="rounded-lg bg-emerald-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-emerald-700"
                onClick={() => serverState.log_summit()}
              >
                Log a summit
              </button>
            </div>
          </section>

          <section className="rounded-xl border border-stone-200 bg-white p-4">
            <h2 className="mb-2 text-xs font-semibold uppercase tracking-wider text-stone-400">
              useLocation()
            </h2>
            <dl className="divide-y divide-stone-100">
              <Stat label="pathname">{pathname}</Stat>
              <Stat label="route">{route}</Stat>
              <Stat label="params">{JSON.stringify(params)}</Stat>
              <Stat label="pending">{String(pending)}</Stat>
            </dl>
          </section>

          <section className="rounded-xl border border-stone-200 bg-white p-4">
            <h2 className="mb-2 text-xs font-semibold uppercase tracking-wider text-stone-400">
              Router options
            </h2>
            <Toggle
              label="View transitions"
              hint="Morph the nav pill and peak hero between pages"
              checked={viewTransitions}
              onChange={(value) => setOption("viewTransitions", value)}
            />
            <Toggle
              label="Prefetch on hover"
              hint="Peak pages take 400 ms on the server; prefetching hides it"
              checked={prefetch}
              onChange={(value) => setOption("prefetch", value)}
            />
          </section>

          <section className="rounded-xl border border-stone-200 bg-white p-4">
            <h2 className="mb-2 text-xs font-semibold uppercase tracking-wider text-stone-400">
              Scratch notes
            </h2>
            <textarea
              className="h-24 w-full resize-none rounded-lg border border-stone-200 p-2 text-sm focus:outline-emerald-500"
              placeholder="Type here, then click around. It stays."
              value={notes}
              onChange={(event) => setNotes(event.target.value)}
            />
          </section>
        </aside>
      </div>
    </div>
  );
};

export default Layout;
