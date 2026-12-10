# Client router demo

A small Mountaineer app, "Basecamp", for trying client-side navigation by hand. Every link is a plain `<a href>`. A panel beside each page shows what the router is doing.

## Run it

```bash
cd examples/client_router_demo
uv sync
(cd router_demo/views && npm install)

uv run runserver   # http://127.0.0.1:5010
```

`uv sync` installs Mountaineer from this checkout, so the first run compiles the Rust extension.

## What to try

The home page has the same list as steps. In short:

- **Layouts stay mounted.** Type into *Scratch notes* in the root layout, then click around. The note stays, *Document loaded at* doesn't change, and *Client navigations* counts up.
- **Layouts get new render data.** The root layout's `render()` runs on every navigation. Its timestamp and call count update in the mounted component.
- **Location hooks.** The nav pill, the active peak and the progress bar come from `useLocation()` and `useNavigationPending()`. The sidebar shows their values.
- **Nested layouts.** `/peaks/*` pages share `app/peaks/layout.tsx`, whose filter box keeps its text as you move between peaks. Leave `/peaks` and that layout unmounts.
- **Page state is per URL path.** Each peak page remounts, so its star rating resets. On `/journal`, the season filters change only the query string, so the page's draft text survives.
- **Prefetch.** A peak's `render()` waits 400 ms. Hover *Next* before clicking and *Last navigation* drops to a few milliseconds. *Next, no prefetch* has `data-mountaineer-prefetch="false"` and always waits.
- **View transitions.** Turn them on in the sidebar. The nav pill, the active peak in the list and the peak hero then morph between pages.
- **`navigate()` from code.** On `/journal`, the button fades the page out and only then calls `navigate()`.
- **Back and Forward** go through the router and restore your scroll position.
- **`error.tsx`.** On a peak page, *Break this page* throws during render. `app/peaks/error.tsx` replaces only the page; the peak list and sidebar stay mounted. Its buttons call `reset()` and `retry()`.
- **When the browser takes over:**
  - *Hard reload* has `data-mountaineer-reload`.
  - *Log out* points at a plain FastAPI route rather than a page, so the router never prefetches or intercepts it.
