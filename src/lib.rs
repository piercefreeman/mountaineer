use log::debug;
use mountaineer_ssr::Error as SsrError;
use mountaineer_vite::{
    EntryFrame, Entrypoint, ProductionConfig as FrontendProductionConfig,
    SsrConfig as FrontendSsrConfig,
};
use pyo3::exceptions::{PyConnectionAbortedError, PyRuntimeError, PySystemExit, PyValueError};
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyString};
use std::future::Future;

mod cli;
pub mod client_builder;
mod lexers;
mod logging;
mod source_map;

#[macro_use]
extern crate lazy_static;

// Export mainly for use in benchmarks
pub use lexers::strip_js_comments;
pub use mountaineer_ssr::Runtime as SsrRuntime;
pub use source_map::{
    make_source_map_paths_absolute, update_source_map_path, MapMetadata, SourceMapParser,
    VLQDecoder,
};

fn run_cli(program: &str, command: impl Future<Output = cli::Result<()>>) -> PyResult<()> {
    let runtime = tokio::runtime::Runtime::new()
        .map_err(|error| PyRuntimeError::new_err(error.to_string()))?;
    if let Err(error) = runtime.block_on(command) {
        if let Some(error) = error.downcast_ref::<clap::Error>() {
            error
                .print()
                .map_err(|print_error| PyRuntimeError::new_err(print_error.to_string()))?;
            return Err(PySystemExit::new_err(error.exit_code()));
        }
        cli::report_error(program, error.as_ref());
        return Err(PySystemExit::new_err(1));
    }
    Ok(())
}

#[pyfunction]
fn run_dev(py: Python<'_>, args: Vec<String>) -> PyResult<()> {
    run_cli(
        "mountaineer-dev",
        cli::run_development(&args, python_executable(py)?),
    )
}

#[pyfunction]
fn run_prod(py: Python<'_>, args: Vec<String>) -> PyResult<()> {
    run_cli(
        "mountaineer-prod",
        cli::run_production(&args, python_executable(py)?),
    )
}

#[pyfunction]
fn run_watch(py: Python<'_>, args: Vec<String>) -> PyResult<()> {
    run_cli(
        "mountaineer-watch",
        cli::run_watch(&args, python_executable(py)?),
    )
}

fn python_executable(py: Python<'_>) -> PyResult<String> {
    py.import("sys")?.getattr("executable")?.extract()
}

#[pyfunction]
fn build_frontend(
    frontend_root: String,
    client_output_dir: String,
    ssr_output_dir: String,
    entrypoints: Vec<(String, Vec<(String, bool)>)>,
    styles: Vec<String>,
    minify: bool,
) -> PyResult<()> {
    let runtime = tokio::runtime::Runtime::new()
        .map_err(|error| PyRuntimeError::new_err(error.to_string()))?;
    runtime
        .block_on(mountaineer_vite::build_production(
            FrontendProductionConfig {
                frontend_root: frontend_root.into(),
                client_output_dir: client_output_dir.into(),
                ssr_output_dir: ssr_output_dir.into(),
                entrypoints: entrypoints
                    .into_iter()
                    .map(|(name, frames)| Entrypoint {
                        name,
                        frames: frames
                            .into_iter()
                            .map(|(path, error)| EntryFrame {
                                path: path.into(),
                                error,
                            })
                            .collect(),
                    })
                    .collect(),
                styles: styles.into_iter().map(Into::into).collect(),
                minify,
            },
        ))
        .map_err(|error| PyRuntimeError::new_err(error.to_string()))
}

#[pyfunction]
fn compile_frontend_ssr(
    frontend_root: String,
    views: Vec<String>,
) -> PyResult<(String, Option<String>)> {
    let runtime = tokio::runtime::Runtime::new()
        .map_err(|error| PyRuntimeError::new_err(error.to_string()))?;
    let compiled = runtime
        .block_on(mountaineer_vite::compile_ssr(FrontendSsrConfig {
            frontend_root: frontend_root.into(),
            views: views.into_iter().map(Into::into).collect(),
        }))
        .map_err(|error| PyRuntimeError::new_err(error.to_string()))?;
    Ok((compiled.script, compiled.source_map))
}

/// Generate managed TypeScript client files from a Mountaineer envelope.
#[pyfunction]
fn build_client(payload: String) -> PyResult<()> {
    client_builder::build(&payload).map_err(|error| PyRuntimeError::new_err(error.to_string()))
}

#[pymodule]
fn mountaineer(_py: Python<'_>, m: &Bound<'_, PyModule>) -> PyResult<()> {
    // Initialize our logger with environment-based configuration
    logging::init_logger();

    m.add_class::<MapMetadata>()?;
    m.add_function(wrap_pyfunction!(run_dev, m)?)?;
    m.add_function(wrap_pyfunction!(run_prod, m)?)?;
    m.add_function(wrap_pyfunction!(run_watch, m)?)?;
    m.add_function(wrap_pyfunction!(build_frontend, m)?)?;
    m.add_function(wrap_pyfunction!(compile_frontend_ssr, m)?)?;
    m.add_function(wrap_pyfunction!(build_client, m)?)?;

    #[pyfn(m)]
    #[pyo3(name = "render_ssr", signature = (js_string, hard_timeout, data_json=None, prelude=""))]
    fn render_ssr<'py>(
        py: Python<'py>,
        js_string: &str,
        hard_timeout: u64,
        data_json: Option<&str>,
        prelude: &str,
    ) -> PyResult<Bound<'py, PyString>> {
        /*
         * :param js_string: the ssr compiled .js bundle to execute in V8. Each render
         *   runs in a fresh context on the calling thread's reused isolate.
         * :param hard_timeout: after this many milliseconds, the V8 engine will terminate
         *   the render. Use 0 for no timeout.
         * :param data_json: JSON parsed into the SERVER_DATA global before each render
         * :param prelude: script run once before the bundle is first evaluated (polyfills)
         *
         * The GIL is released while V8 runs, so separate Python threads render in parallel.
         *
         * :raises ConnectionAbortedError: if the hard_timeout is reached
         * :raises ValueError: if the V8 engine throws an exception, since there's probably
         *   something wrong with the script
         */
        let hard_timeout =
            (hard_timeout > 0).then(|| std::time::Duration::from_millis(hard_timeout));
        let result_value = py
            .allow_threads(|| mountaineer_ssr::render(prelude, js_string, data_json, hard_timeout));

        match result_value {
            Ok(result) => Ok(PyString::new(py, &result)),
            Err(err) => match err {
                SsrError::Timeout(message) => Err(PyConnectionAbortedError::new_err(message)),
                SsrError::JavaScript(message) => Err(PyValueError::new_err(message)),
            },
        }
    }

    #[pyfn(m)]
    #[pyo3(name = "parse_source_map_mappings")]
    fn parse_source_map_mappings(py: Python<'_>, mapping: String) -> PyResult<Bound<'_, PyDict>> {
        if cfg!(debug_assertions) {
            debug!("Running in debug mode");
        }

        let mut parser = SourceMapParser::new(VLQDecoder::new());

        let result = parser.parse_mapping(&mapping);

        match result {
            Ok(result) => {
                let result_py = result.into_pyobject(py)?;
                Ok(result_py)
            }
            Err(_err) => Err(PyValueError::new_err("Unable to parse source map mappings")),
        }
    }

    Ok(())
}
