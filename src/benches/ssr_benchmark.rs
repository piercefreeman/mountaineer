use criterion::{black_box, criterion_group, criterion_main, Criterion};
use std::fs::read_to_string;

use mountaineer::SsrRuntime;

fn criterion_benchmark(c: &mut Criterion) {
    // Assume we're being called from the project root, where the Cargo.toml is located.
    // A simple but relatively complete example of the full React package and a tsx component.
    let prelude = read_to_string("src/benches/fixtures/ssr_polyfill_archive.js").unwrap();
    let source = read_to_string("src/benches/fixtures/home_controller_ssr_with_react.js").unwrap();

    c.bench_function("cold_render", |b| {
        b.iter(|| {
            SsrRuntime::new()
                .render(&prelude, black_box(&source), Some("{}"), None)
                .unwrap()
        })
    });

    let mut runtime = SsrRuntime::new();
    c.bench_function("reused_isolate_render", |b| {
        b.iter(|| {
            runtime
                .render(&prelude, black_box(&source), Some("{}"), None)
                .unwrap()
        })
    });
}

criterion_group!(benches, criterion_benchmark);
criterion_main!(benches);
