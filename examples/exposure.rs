//! Release-mode, in-memory rendering benchmark. No decode, allocation or IO in the timed loop.
use capture_core::{
    render::{Cpu, RenderBackend},
    Preset,
};
use std::{hint::black_box, time::Instant};
fn main() {
    let original: Vec<u8> = (0..1536 * 1024 * 4)
        .map(|i| (i * 17 + i / 13) as u8)
        .collect();
    let mut data = original.clone();
    let preset = Preset::new([("exposure", 1.0)]).unwrap();
    Cpu.render_rgba(&mut data, &preset).unwrap();
    let mut times = [0.0; 21];
    for ms in &mut times {
        data.copy_from_slice(&original);
        let t = Instant::now();
        Cpu.render_rgba(black_box(&mut data), &preset).unwrap();
        *ms = t.elapsed().as_secs_f64() * 1000.0;
        black_box(&data);
    }
    times.sort_by(f64::total_cmp);
    let sum: u64 = data.iter().map(|v| u64::from(*v)).sum();
    println!(
        "1536x1024 RGBA +1 EV median_ms={:.3} p95_ms={:.3} sum={sum}",
        times[10], times[19]
    );
}
