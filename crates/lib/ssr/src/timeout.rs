//! Hard render timeouts enforced by a single shared watchdog thread.
//!
//! Instead of running each render on a dedicated thread and killing that
//! thread at the OS level, the render thread registers its isolate with the
//! watchdog. When the deadline passes, the watchdog asks V8 to terminate the
//! running script, which unwinds the JavaScript stack and returns control to
//! the render thread with every Rust and V8 invariant intact.

use std::sync::{Condvar, Mutex, OnceLock};
use std::thread;
use std::time::{Duration, Instant};

struct Entry {
    id: u64,
    deadline: Instant,
    handle: v8::IsolateHandle,
    fired: bool,
}

#[derive(Default)]
struct State {
    next_id: u64,
    entries: Vec<Entry>,
}

#[derive(Default)]
struct Watchdog {
    state: Mutex<State>,
    wake: Condvar,
}

fn watchdog() -> &'static Watchdog {
    static WATCHDOG: OnceLock<&'static Watchdog> = OnceLock::new();
    WATCHDOG.get_or_init(|| {
        let watchdog: &'static Watchdog = Box::leak(Box::default());
        thread::Builder::new()
            .name("mountaineer-ssr-watchdog".into())
            .spawn(move || watchdog.run())
            .expect("Failed to spawn the SSR watchdog thread");
        watchdog
    })
}

impl Watchdog {
    fn run(&self) {
        let mut state = self.state.lock().unwrap();
        loop {
            let now = Instant::now();
            let mut next_deadline: Option<Instant> = None;
            for entry in state.entries.iter_mut().filter(|entry| !entry.fired) {
                if entry.deadline <= now {
                    entry.handle.terminate_execution();
                    entry.fired = true;
                } else {
                    next_deadline = Some(match next_deadline {
                        Some(deadline) => deadline.min(entry.deadline),
                        None => entry.deadline,
                    });
                }
            }

            state = match next_deadline {
                Some(deadline) => {
                    self.wake
                        .wait_timeout(state, deadline.saturating_duration_since(now))
                        .unwrap()
                        .0
                }
                None => self.wake.wait(state).unwrap(),
            };
        }
    }
}

/// A registered deadline for one render. Disarm it once the render returns.
pub(crate) struct Deadline {
    id: u64,
}

impl Deadline {
    /// Starts watching `handle`, terminating its execution after `timeout`.
    pub(crate) fn arm(handle: v8::IsolateHandle, timeout: Duration) -> Self {
        let watchdog = watchdog();
        let mut state = watchdog.state.lock().unwrap();
        state.next_id += 1;
        let id = state.next_id;
        state.entries.push(Entry {
            id,
            deadline: Instant::now() + timeout,
            handle,
            fired: false,
        });
        watchdog.wake.notify_one();
        Self { id }
    }

    /// Stops watching the isolate. Returns whether the watchdog terminated it.
    ///
    /// Once this returns, the watchdog can no longer touch the isolate, so a
    /// caller that sees `true` can safely cancel the pending termination.
    pub(crate) fn disarm(self) -> bool {
        let fired = Self::remove(self.id);
        std::mem::forget(self);
        fired
    }

    fn remove(id: u64) -> bool {
        let mut state = watchdog().state.lock().unwrap();
        let Some(index) = state.entries.iter().position(|entry| entry.id == id) else {
            return false;
        };
        state.entries.swap_remove(index).fired
    }
}

impl Drop for Deadline {
    fn drop(&mut self) {
        Self::remove(self.id);
    }
}
