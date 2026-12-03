# SSR performance notes

## Decision: every render gets a fresh V8 context

We keep per-request isolation in server rendering, even though reusing an already
evaluated context is faster. A Node SSR server evaluates each module once per process,
so module-level state is shared by every request, and leaking one user's data into
another user's page through a module-scope store, cache or library singleton is a
well-known failure mode there. Mountaineer has always run each render on a clean slate,
so existing apps may hold module-level state that was safe until now. Reusing contexts
would turn that into silent cross-request leaks, so we don't.

What we do instead: each SSR thread keeps one long-lived V8 isolate and creates a new
context for every render. V8's per-isolate compilation cache makes recompiling a bundle
it has already seen almost free, so most of the cost of the old implementation goes away
while no JavaScript global or module state outlives its request.

Revisit only with an explicit opt-in for pages known to be stateless, not as a default.

## Measurements (Dec 2026, Apple Silicon, 10 cores)

`./benchmarking/load_test.sh <workers> <requests> <concurrency...>` against the
`ci_webapp` fixture in production mode. `/complex/{id}/` returns a fresh uuid on every
render, so every request misses the render cache; `/detail/{id}/` always hits it.

V8 cost of one render of the complex page:

| Mode | Per render |
| --- | --- |
| New isolate + compile per request (original) | ~7ms of an ~11ms request |
| Fresh context on a reused isolate (current) | ~0.7ms |
| Reused, already-evaluated context (rejected) | ~0.05ms |

Requests per second, cache misses (measured with 4 render threads per process, the
default at the time):

| Setup | Original | Fresh context (current) | Reused context (rejected) |
| --- | --- | --- | --- |
| 1 worker, concurrency 32 | 89 | 2,711 | 2,797 |
| 4 workers, concurrency 64 | — | 3,978 | 8,991 |

Requests per second, cache hits: 348 → 5,478 (1 worker, concurrency 32).

The original engine held the GIL and rendered on the event loop thread, so throughput
didn't improve with concurrency and a slow render stalled every other request in the
worker. Renders now release the GIL and run on a dedicated render thread, off the event
loop.

Each process defaults to one render thread (`MOUNTAINEER_SSR_THREADS=1`). Production
scales across cores with `uvicorn --workers`, so extra threads per process would mostly
compete with the other workers for the same cores while adding an isolate each. Raise
the setting for single-process deployments on multi-core machines: a CPU-heavy render
went from 262 renders/s on one thread to 2,013 on eight within one process.

## Memory

Each SSR thread's isolate settles at about 60–75MB of V8 heap because discarded
contexts are collected lazily. It stays bounded (checked over 60k renders), and forcing
collection with `low_memory_notification` didn't lower the peak, only added latency. A
production process with 4 SSR threads ran at roughly 330–380MB RSS. Budget the render
heap as `workers × MOUNTAINEER_SSR_THREADS × ~75MB`.

## Possible next steps

- Share compiled code across threads with V8's code cache, so each thread doesn't
  compile a page from scratch the first time it renders it (~3ms once per page per thread).
- A per-isolate heap limit could trim memory, but V8 aborts the process when a render
  exceeds it, so it needs a near-heap-limit callback first.

## V8 platform

We initialize V8 with `new_unprotected_default_platform`. The default platform guards JIT
memory with memory protection keys (PKU), which only grants access to the thread that
initialized V8 and threads it spawns afterwards. SSR threads come from Python's thread
pool, so on CPUs with PKU (recent Intel Xeons, such as some GitHub Actions runners) every
render on another thread segfaulted.
