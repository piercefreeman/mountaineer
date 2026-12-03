//
// Copyright (c) 2023 Pierce Freeman <pierce@freeman.vc>
// Copyright (c) 2018 Valerio Ageno <valerioageno@yahoo.it>
//
// Permission is hereby granted, free of charge, to any
// person obtaining a copy of this software and associated
// documentation files (the "Software"), to deal in the
// Software without restriction, including without
// limitation the rights to use, copy, modify, merge,
// publish, distribute, sublicense, and/or sell copies of
// the Software, and to permit persons to whom the Software
// is furnished to do so, subject to the following
// conditions:
//
// The above copyright notice and this permission notice
// shall be included in all copies or substantial portions
// of the Software.
//
// THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF
// ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED
// TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A
// PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT
// SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY
// CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION
// OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR
// IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER
// DEALINGS IN THE SOFTWARE.

use crate::timeout::Deadline;
use crate::{Error, Result};
use std::io::Write;
use std::sync::{Arc, Mutex, Once};
use std::time::Duration;

type Writer = Arc<Mutex<dyn Write + Send + 'static>>;

const ENTRY_POINT: &str = "SSR";
const SERVER_DATA: &str = "SERVER_DATA";
const CONSOLE_TYPES: [&str; 5] = ["log", "warn", "info", "debug", "error"];

struct LoggerData {
    console_type: &'static str,
    stdout: Writer,
}

pub(crate) fn initialize() {
    static INIT: Once = Once::new();
    INIT.call_once(|| {
        v8::icu::set_common_data_73(deno_core_icudata::ICU_DATA).unwrap();
        // The default platform protects V8's JIT memory with memory protection
        // keys (PKU). Only the thread that initializes V8, and threads it spawns
        // afterwards, get access to that memory, so rendering on any other
        // thread segfaults on CPUs with PKU. Our render threads are created by
        // Python's thread pool (or the test harness) independently of whichever
        // thread happens to initialize V8 first, so use the unprotected platform.
        let platform = v8::new_unprotected_default_platform(0, false).make_shared();
        v8::V8::initialize_platform(platform);
        v8::V8::initialize();
    });
}

/// A reusable V8 isolate that renders every request in a fresh context.
///
/// Creating an isolate and compiling a bundle (React plus the page) from
/// scratch dominates the cost of a cold render. The runtime keeps one isolate
/// alive, so V8's per-isolate compilation cache turns recompiling an
/// already-seen bundle into a cache lookup. Every render still gets a brand-new
/// context, so no JavaScript global or module state outlives the request that
/// created it. See `benchmarking/NOTES.md` for why we keep that isolation
/// and the measurements behind it.
///
/// A runtime is bound to the thread that created it.
pub struct Runtime {
    logger: Box<[LoggerData]>,
    isolate: v8::OwnedIsolate,
}

impl Runtime {
    /// Creates a runtime that writes `console.*` output to stdout.
    pub fn new() -> Self {
        Self::with_writer(Arc::new(Mutex::new(std::io::stdout())))
    }

    fn with_writer(stdout: Writer) -> Self {
        initialize();
        Self {
            logger: CONSOLE_TYPES
                .map(|console_type| LoggerData {
                    console_type,
                    stdout: stdout.clone(),
                })
                .into(),
            isolate: v8::Isolate::new(Default::default()),
        }
    }

    /// Renders `source` by concatenating the output of every function on its
    /// `SSR` entry-point object.
    ///
    /// `prelude` runs before the bundle (polyfills). `data_json` is parsed into
    /// the `SERVER_DATA` global before either runs.
    pub fn render(
        &mut self,
        prelude: &str,
        source: &str,
        data_json: Option<&str>,
        hard_timeout: Option<Duration>,
    ) -> Result<String> {
        // Clear any termination left behind by a render that unwound before it
        // could clean up after itself.
        self.isolate.cancel_terminate_execution();

        let mut deadline = None;
        let result =
            self.render_in_new_context(prelude, source, data_json, hard_timeout, &mut deadline);

        // Once disarmed the watchdog can no longer terminate this isolate, so a
        // termination it already requested can be cleared for the next render.
        if deadline.is_some_and(Deadline::disarm) {
            self.isolate.cancel_terminate_execution();
            if result.is_err() {
                return Err(Error::Timeout("Function execution timed out".into()));
            }
        }
        result
    }

    fn render_in_new_context(
        &mut self,
        prelude: &str,
        source: &str,
        data_json: Option<&str>,
        hard_timeout: Option<Duration>,
        deadline: &mut Option<Deadline>,
    ) -> Result<String> {
        let scope = &mut v8::HandleScope::new(&mut self.isolate);
        let mut context = v8::Context::new(scope, Default::default());
        let scope = &mut v8::ContextScope::new(scope, context);
        Self::inject_logger(&mut context, scope, &self.logger);

        let try_catch = &mut v8::TryCatch::new(scope);
        Self::set_server_data(try_catch, data_json)?;

        // Only page code can run away, so the deadline covers just the part of
        // the render that executes it. Setting up the context never runs user
        // code, and V8 isn't built to be terminated in the middle of that.
        *deadline =
            hard_timeout.map(|timeout| Deadline::arm(try_catch.thread_safe_handle(), timeout));

        if !prelude.is_empty() {
            Self::run_script(try_catch, prelude, "Prelude")?;
        }
        // Compile the bundle as its own script so stack trace line numbers
        // refer to the bundle as written.
        let result = Self::run_script(try_catch, &format!("{source}\n;{ENTRY_POINT}"), "Script")?;
        let Some(entry) = result.to_object(try_catch) else {
            return Err(Error::JavaScript(Self::extract_exception_message(
                try_catch,
                "Result is not an object",
            )));
        };

        let undefined = v8::undefined(try_catch).into();
        let mut rendered = String::new();
        for (name, function) in Self::entrypoint_functions(try_catch, entry)? {
            let result = function.call(try_catch, entry.into(), &[undefined]);
            let Some(result) = result.filter(|_| !try_catch.has_caught()) else {
                return Err(Error::JavaScript(Self::extract_exception_message(
                    try_catch,
                    &format!("Error calling function '{name}'"),
                )));
            };
            rendered.push_str(&result.to_rust_string_lossy(try_catch));
        }

        Ok(rendered)
    }

    fn run_script<'s>(
        try_catch: &mut v8::TryCatch<'s, v8::HandleScope>,
        code: &str,
        label: &str,
    ) -> Result<v8::Local<'s, v8::Value>> {
        let Some(code) = v8::String::new(try_catch, code) else {
            return Err(Error::JavaScript("Failed to create code string".into()));
        };
        let Some(script) = v8::Script::compile(try_catch, code, None) else {
            return Err(Error::JavaScript(Self::extract_exception_message(
                try_catch,
                &format!("{label} compilation failed"),
            )));
        };
        script.run(try_catch).ok_or_else(|| {
            Error::JavaScript(Self::extract_exception_message(
                try_catch,
                &format!("{label} execution failed"),
            ))
        })
    }

    fn set_server_data(
        try_catch: &mut v8::TryCatch<v8::HandleScope>,
        data_json: Option<&str>,
    ) -> Result<()> {
        let value = match data_json {
            Some(data_json) => {
                let Some(text) = v8::String::new(try_catch, data_json) else {
                    return Err(Error::JavaScript(
                        "Failed to create SERVER_DATA string".into(),
                    ));
                };
                let Some(value) = v8::json::parse(try_catch, text) else {
                    return Err(Error::JavaScript(Self::extract_exception_message(
                        try_catch,
                        "Failed to parse SERVER_DATA",
                    )));
                };
                value
            }
            None => v8::undefined(try_catch).into(),
        };
        let global = try_catch.get_current_context().global(try_catch);
        let key = v8::String::new(try_catch, SERVER_DATA).unwrap();
        global.set(try_catch, key.into(), value);
        Ok(())
    }

    fn inject_logger(
        context: &mut v8::Local<'_, v8::Context>,
        scope: &mut v8::ContextScope<'_, v8::HandleScope<'_>>,
        logger_data: &[LoggerData],
    ) {
        let global = context.global(scope);
        let console_key =
            v8::String::new(scope, "console").unwrap_or_else(|| v8::String::empty(scope));
        let console_obj = global
            .get(scope, console_key.into())
            .and_then(|v| v.to_object(scope))
            .unwrap_or_else(|| {
                let obj = v8::ObjectTemplate::new(scope).new_instance(scope).unwrap();
                global.set(scope, console_key.into(), obj.into());
                obj
            });

        for data in logger_data {
            // The logger data lives in a boxed slice owned by the runtime, which
            // outlives every context it creates, so the raw pointer stays valid.
            // V8 functions take plain function pointers rather than closures, so we
            // pass the pointer through a v8::External.
            let logger_data_external =
                v8::External::new(scope, data as *const LoggerData as *mut std::ffi::c_void);

            let logger_fn = v8::Function::builder(
                move |scope: &mut v8::HandleScope,
                      args: v8::FunctionCallbackArguments,
                      mut ret_val: v8::ReturnValue| {
                    let data = args.data();
                    let logger_data = if data.is_external() {
                        let external = v8::Local::<v8::External>::try_from(data).unwrap();
                        let logger_data_ptr = external.value();
                        unsafe { &*(logger_data_ptr as *const LoggerData) }
                    } else {
                        panic!("Expected logger data to be passed as external data");
                    };

                    let values = (0..args.length())
                        .map(|i| {
                            let value = args.get(i);
                            (
                                Self::format_console_value(scope, value),
                                value.is_object() && !value.is_native_error(),
                            )
                        })
                        .collect::<Vec<_>>();

                    let mut stdout_lock = logger_data.stdout.lock().unwrap();
                    writeln!(
                        stdout_lock,
                        "{}",
                        Self::render_console_line(
                            logger_data.console_type,
                            &values,
                            console::colors_enabled(),
                        )
                    )
                    .expect("Failed to write to stdout");

                    ret_val.set_undefined();
                },
            )
            .data(logger_data_external.into())
            .build(scope)
            .unwrap();

            let console_type_key = v8::String::new(scope, data.console_type).unwrap();
            console_obj.set(scope, console_type_key.into(), logger_fn.into());
        }
    }

    fn render_console_line(console_type: &str, values: &[(String, bool)], color: bool) -> String {
        let level_style = match console_type {
            "warn" => mountaineer_terminal::warning(),
            "error" => mountaineer_terminal::error(),
            _ => mountaineer_terminal::muted(),
        };
        let prefix = format!(
            "  {} {}",
            mountaineer_terminal::info()
                .force_styling(color)
                .apply_to("[SSR]"),
            level_style
                .force_styling(color)
                .apply_to(format!("[{console_type}]"))
        );
        let message = values
            .iter()
            .map(|(value, structured)| {
                if color && *structured {
                    mountaineer_terminal::payload()
                        .force_styling(true)
                        .apply_to(value)
                        .to_string()
                } else {
                    value.clone()
                }
            })
            .collect::<Vec<_>>()
            .join(" ");
        format!("{prefix} {message}")
    }

    fn format_console_value(scope: &mut v8::HandleScope, value: v8::Local<v8::Value>) -> String {
        if value.is_object() && !value.is_native_error() {
            let serialized = {
                let try_catch = &mut v8::TryCatch::new(scope);
                v8::json::stringify(try_catch, value)
                    .map(|json| json.to_rust_string_lossy(try_catch))
            };
            if let Some(serialized) = serialized {
                return serialized;
            }
        }
        value
            .to_string(scope)
            .map(|text| text.to_rust_string_lossy(scope))
            .unwrap_or_else(|| "<unprintable>".to_string())
    }

    fn extract_exception_message(
        try_catch: &mut v8::TryCatch<v8::HandleScope>,
        user_msg: &str,
    ) -> String {
        if try_catch.has_terminated() {
            return format!("{user_msg}: execution was terminated");
        }
        if let Some(exception) = try_catch.exception() {
            let exceptions = try_catch.stack_trace();
            let mut scope = v8::EscapableHandleScope::new(try_catch);

            let msg = exception.to_rust_string_lossy(&mut scope);
            let maybe_stack = exceptions.map_or_else(String::new, |trace| {
                format!("\nStack: {}", trace.to_rust_string_lossy(&mut scope))
            });

            format!("{user_msg}: {msg}{maybe_stack}")
        } else {
            "An unknown error occurred".to_string()
        }
    }

    fn entrypoint_functions<'b>(
        scope: &mut v8::TryCatch<'b, v8::HandleScope>,
        object: v8::Local<v8::Object>,
    ) -> Result<Vec<(String, v8::Local<'b, v8::Function>)>> {
        let Some(properties) = object.get_own_property_names(scope, Default::default()) else {
            return Err(Error::JavaScript(Self::extract_exception_message(
                scope,
                "Failed to inspect the SSR entry point",
            )));
        };
        let mut functions = Vec::with_capacity(properties.length() as usize);

        for index in 0..properties.length() {
            let Some(property) = properties.get_index(scope, index) else {
                return Err(Error::JavaScript(format!(
                    "Failed to read SSR entry point property {index}"
                )));
            };
            let name = property
                .to_string(scope)
                .map(|name| name.to_rust_string_lossy(scope))
                .unwrap_or_else(|| index.to_string());
            let mut child_scope = v8::EscapableHandleScope::new(scope);
            let Some(value) = object.get(&mut child_scope, property) else {
                return Err(Error::JavaScript(format!(
                    "Failed to read SSR entry point property '{name}'"
                )));
            };
            let function = v8::Local::<v8::Function>::try_from(value).map_err(|_| {
                Error::JavaScript(format!(
                    "SSR entry point property '{name}' is not a function"
                ))
            })?;
            functions.push((name, child_scope.escape(function)));
        }

        Ok(functions)
    }
}

impl Default for Runtime {
    fn default() -> Self {
        Self::new()
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::Instant;

    fn render(source: &str) -> Result<String> {
        Runtime::new().render("", source, None, None)
    }

    #[test]
    fn render_no_timeout() {
        let result = crate::render(
            "",
            r##"var SSR = { renderToString: () => "<html></html>" };"##,
            None,
            None,
        );
        assert_eq!(result.unwrap(), "<html></html>");
    }

    #[test]
    fn render_ignores_a_trailing_line_comment() {
        let result = render(
            "var SSR = { renderToString: () => \"<html></html>\" };\n//# sourceMappingURL=ssr.js.map",
        );
        assert_eq!(result.unwrap(), "<html></html>");
    }

    #[test]
    fn render_with_timeout() {
        let result = crate::render(
            "",
            r##"var SSR = { renderToString: () => "<html></html>" };"##,
            None,
            Some(Duration::from_millis(2000)),
        );
        assert_eq!(result.unwrap(), "<html></html>");
    }

    #[test]
    fn check_exception() {
        let result = render(
            r##"
                var SSR = {
                    x: () => {
                        throw new Error('custom_error_text')
                    }
                };"##,
        );

        assert_eq!(
            result,
            Err(Error::JavaScript("Error calling function 'x': Error: custom_error_text\nStack: Error: custom_error_text\n    at Object.x (<anonymous>:4:31)".into()))
        )
    }

    #[test]
    fn renders_entrypoint_functions_in_export_order() {
        let result = render("var SSR = { head: () => '<head>', body: () => '<body>' };");
        assert_eq!(result.unwrap(), "<head><body>");
    }

    #[test]
    fn rejects_non_function_entrypoint_properties() {
        assert!(matches!(
            render("var SSR = { renderToString: 42 };"),
            Err(Error::JavaScript(message)) if message.contains("is not a function")
        ));
    }

    #[test]
    fn prelude_runs_before_the_bundle() {
        let result = Runtime::new().render(
            "var greeting = 'hello';",
            "var SSR = { x: () => greeting };",
            None,
            None,
        );
        assert_eq!(result.unwrap(), "hello");
    }

    #[test]
    fn server_data_is_replaced_on_each_render() {
        let mut runtime = Runtime::new();
        let source = "var SSR = { x: () => SERVER_DATA.page.title };";
        for title in ["first", "second", "third"] {
            let data = format!(r#"{{"page": {{"title": "{title}"}}}}"#);
            assert_eq!(
                runtime.render("", source, Some(&data), None).unwrap(),
                title
            );
        }
    }

    #[test]
    fn globals_do_not_leak_between_renders_of_the_same_bundle() {
        let mut runtime = Runtime::new();
        let source = r#"
            var moduleCache = globalThis.moduleCache || (globalThis.moduleCache = []);
            var SSR = { x: () => {
                moduleCache.push(SERVER_DATA.user);
                return moduleCache.join(",");
            } };"#;

        for user in ["alice", "bob", "carol"] {
            let data = format!(r#"{{"user": "{user}"}}"#);
            assert_eq!(runtime.render("", source, Some(&data), None).unwrap(), user);
        }
    }

    #[test]
    fn prelude_state_does_not_leak_between_renders() {
        let mut runtime = Runtime::new();
        let prelude = "var polyfillCalls = (globalThis.polyfillCalls || 0) + 1;";
        let source = "var SSR = { x: () => String(polyfillCalls) };";
        for _ in 0..3 {
            assert_eq!(runtime.render(prelude, source, None, None).unwrap(), "1");
        }
    }

    #[test]
    fn bundles_do_not_share_globals() {
        let mut runtime = Runtime::new();
        let first = "var SSR = { x: () => { globalThis.leak = 'first'; return 'a'; } };";
        let second = "var SSR = { x: () => typeof globalThis.leak };";
        assert_eq!(runtime.render("", first, None, None).unwrap(), "a");
        assert_eq!(runtime.render("", second, None, None).unwrap(), "undefined");
    }

    #[test]
    fn failed_render_does_not_affect_the_next_render() {
        let mut runtime = Runtime::new();
        let source = r#"
            var SSR = { x: () => {
                globalThis.partial = 'left behind';
                if (SERVER_DATA.fail) throw new Error('boom');
                return typeof globalThis.previous + ':' + (globalThis.previous = 'set');
            } };"#;

        assert!(runtime
            .render("", source, Some(r#"{"fail": true}"#), None)
            .is_err());
        assert_eq!(
            runtime
                .render("", source, Some(r#"{"fail": false}"#), None)
                .unwrap(),
            "undefined:set"
        );
    }

    #[test]
    fn timeout_terminates_and_runtime_recovers() {
        let mut runtime = Runtime::new();
        let source =
            "var SSR = { x: () => { if (SERVER_DATA.spin) { while (true) {} } return 'ok'; } };";

        let start = Instant::now();
        let result = runtime.render(
            "",
            source,
            Some(r#"{"spin": true}"#),
            Some(Duration::from_millis(200)),
        );
        assert_eq!(
            result,
            Err(Error::Timeout("Function execution timed out".into()))
        );
        assert!(start.elapsed() < Duration::from_secs(1));

        let result = runtime.render(
            "",
            source,
            Some(r#"{"spin": false}"#),
            Some(Duration::from_millis(200)),
        );
        assert_eq!(result.unwrap(), "ok");
    }

    #[test]
    fn timeout_during_bundle_evaluation() {
        let result = Runtime::new().render(
            "",
            "while (true) {}; var SSR = {};",
            None,
            Some(Duration::from_millis(100)),
        );
        assert_eq!(
            result,
            Err(Error::Timeout("Function execution timed out".into()))
        );
    }

    #[test]
    fn concurrent_renders_on_separate_threads() {
        let source = "var SSR = { x: () => SERVER_DATA.id };";
        let handles = (0..8)
            .map(|id| {
                std::thread::spawn(move || {
                    (0..50)
                        .map(|_| {
                            crate::render(
                                "",
                                source,
                                Some(&format!(r#"{{"id": "{id}"}}"#)),
                                Some(Duration::from_secs(5)),
                            )
                            .unwrap()
                        })
                        .all(|rendered| rendered == id.to_string())
                })
            })
            .collect::<Vec<_>>();
        assert!(handles.into_iter().all(|handle| handle.join().unwrap()));
    }

    #[test]
    fn test_log_to_stdout() {
        let stdout = Arc::new(Mutex::new(Vec::new()));
        let result = Runtime::with_writer(stdout.clone()).render(
            "",
            r##"
                var SSR = {
                    x: () => {
                        console.log('test log', {
                            answer: 42,
                            nested: { ready: true },
                        });
                        return "<html></html>"
                    }
                };"##,
            None,
            None,
        );

        let result_vector = stdout.lock().unwrap();

        assert_eq!(result, Ok("<html></html>".to_string()));
        assert_eq!(
            String::from_utf8_lossy(&result_vector),
            "  [SSR] [log] test log {\"answer\":42,\"nested\":{\"ready\":true}}\n"
        );
        assert_eq!(
            Runtime::render_console_line(
                "log",
                &[
                    ("test log".to_string(), false),
                    ("{\"answer\":42}".to_string(), true),
                ],
                true,
            ),
            "  \u{1b}[38;2;68;163;248m\u{1b}[1m[SSR]\u{1b}[0m \u{1b}[38;2;176;175;167m[log]\u{1b}[0m test log \u{1b}[38;2;190;190;184m{\"answer\":42}\u{1b}[0m"
        );
    }

    #[test]
    fn test_timezone_succeeds() {
        // More context:
        // https://github.com/denoland/rusty_v8/issues/1444
        // https://github.com/denoland/rusty_v8/pull/603
        let result = render(
            r##"
                var SSR = {
                    x: () => {
                        const value = new Intl.DateTimeFormat(void 0, {
                            timeZone: "America/Los_Angeles",
                        });
                        return value;
                    }
                };"##,
        );

        assert_eq!(result, Ok("[object Intl.DateTimeFormat]".to_string()))
    }
}
