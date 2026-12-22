//! Reproducible synthetic workload for the analysis library.
use capture_core::analysis::{measure_rgbx, rank_stream, Frame, Metrics};
use std::hint::black_box;
use std::time::Instant;

const WIDTH: usize = 64;
const HEIGHT: usize = 48;
const RUNS: usize = 21;

fn raster(seed: usize) -> Vec<u8> {
    (0..WIDTH * HEIGHT)
        .flat_map(|i| {
            let x = i % WIDTH;
            let y = i / WIDTH;
            [
                (x * 13 + seed * 7) as u8,
                (y * 11 + seed * x) as u8,
                (x * y + seed) as u8,
                0,
            ]
        })
        .collect()
}

fn measure(pixels: &[u8]) -> Metrics {
    measure_rgbx(WIDTH, HEIGHT, pixels).unwrap().for_review()
}

// Five shots per burst. Scramble arrival order to exercise the sort.
fn frames(images: &[Vec<u8>], n: usize) -> Vec<Frame> {
    let mut batch: Vec<_> = (0..n)
        .map(|i| {
            let id = i as u64 + 1;
            let mut preview_hash = [0; 32];
            preview_hash[..8].copy_from_slice(&id.to_le_bytes());
            Frame {
                id,
                timestamp_us: (i / 5 * 12_000_000 + i % 5 * 250_000) as i64,
                rejected: i % 7 == 0,
                preview_hash,
                metrics: measure(&images[(i / 5) % images.len()]),
            }
        })
        .collect();
    batch.sort_unstable_by_key(|f| f.id.wrapping_mul(0x9e3779b97f4a7c15));
    batch
}

fn report(name: &str, n: usize, mut run: impl FnMut()) {
    run();
    let mut times = [0.0; RUNS];
    for ms in &mut times {
        let start = Instant::now();
        run();
        *ms = start.elapsed().as_secs_f64() * 1e3;
    }
    times.sort_by(f64::total_cmp);
    println!(
        "{name} n={n} median_ms={:.3} p95_ms={:.3}",
        times[RUNS / 2],
        times[(RUNS * 95).div_ceil(100) - 1]
    );
}

// Synthetic parity records. Fixed numeric fields keep this example dependency-free.
fn fixture(images: &[Vec<u8>]) {
    let mut batch = frames(images, 250);
    for frame in &mut batch {
        // Mix unrelated shots, very sharp rejects and near-identical frames.
        if frame.id % 11 == 0 {
            frame.metrics.dhash ^= 0xffff_ffff;
        }
        if frame.id % 13 == 0 {
            frame.metrics.sharpness = 1.0;
        }
        if frame.id % 17 == 0 {
            frame.metrics.brightness = 1.0;
        }
        if frame.id % 3 == 0 {
            frame.metrics.sharpness += 10.0;
        }
    }
    let ranked = rank_stream(&batch).unwrap();
    batch.sort_unstable_by_key(|f| f.id);
    for (frame, rank) in batch.iter().zip(ranked) {
        let m = frame.metrics;
        println!(
            "{} {} {} {} {} {} {} {} {:016x} {} {} {} {} {}",
            frame.id,
            frame.timestamp_us,
            u8::from(frame.rejected),
            m.brightness,
            m.sharpness,
            m.shadow_clip,
            m.highlight_clip,
            m.aspect,
            m.dhash,
            rank.quality,
            rank.burst_id.unwrap_or(0),
            rank.burst_rank,
            rank.burst_size,
            u8::from(rank.keeper)
        );
    }
}

fn main() {
    let images: Vec<_> = (0..256).map(raster).collect();
    if std::env::args().nth(1).as_deref() == Some("--fixture") {
        return fixture(&images);
    }
    println!("RGBX {WIDTH}x{HEIGHT}, {RUNS} measured iterations after one warm-up");
    for n in [1000, 10_000, 100_000] {
        let batch = frames(&images, n);
        let keepers = rank_stream(&batch)
            .unwrap()
            .iter()
            .filter(|r| r.keeper)
            .count();
        assert_eq!(keepers, n / 5);
        report("measure", n, || {
            for i in 0..n {
                black_box(measure(black_box(&images[i % images.len()])));
            }
        });
        report("rank", n, || {
            black_box(rank_stream(black_box(&batch)).unwrap());
        });
    }
}
