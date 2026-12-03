//! Embedded-V8 server-side rendering for Mountaineer.

#![warn(missing_docs)]

mod error;
mod renderer;
mod timeout;

use log::debug;
use std::cell::RefCell;
use std::time::Duration;

// V8's ETW tracing and ICU's time zone detection call into advapi32, which the
// prebuilt V8 archive doesn't link on its own.
#[cfg(windows)]
#[link(name = "advapi32")]
extern "system" {}

pub use error::Error;
pub use renderer::Runtime;

/// Result returned by the SSR component.
pub type Result<T> = std::result::Result<T, Error>;

thread_local! {
    static RUNTIME: RefCell<Option<Runtime>> = const { RefCell::new(None) };
}

/// Renders the conventional `SSR` entry point on this thread's runtime.
///
/// Each calling thread lazily creates one V8 isolate and reuses it for later
/// renders on that thread; every render still runs in a fresh context.
/// Threads render in parallel without coordinating.
pub fn render(
    prelude: &str,
    source: &str,
    data_json: Option<&str>,
    hard_timeout: Option<Duration>,
) -> Result<String> {
    debug!("SSR execution starting with hard timeout: {hard_timeout:?}");
    RUNTIME.with(|runtime| {
        runtime
            .borrow_mut()
            .get_or_insert_with(Runtime::new)
            .render(prelude, source, data_json, hard_timeout)
    })
}
