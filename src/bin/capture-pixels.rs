//! One raw frame in, one raw frame or one measurement record out.
#![forbid(unsafe_code)]

use capture_core::{
    analysis::{channel_clipping_rgbx, measure_rgbx},
    render::{Cpu, RenderBackend},
    Preset, CONTROLS,
};
use std::io::{self, Read, Write};
use std::process::ExitCode;

const USAGE: &str =
    "usage: capture-pixels --self-test | render WIDTH HEIGHT CONTROL=VALUE ... | measure WIDTH HEIGHT | cube WIDTH HEIGHT TABLE_BYTES [--amount 0..1]";
const MAX_PIXELS: usize = 16 * 1024 * 1024;

fn read_frame(size: usize) -> Result<Vec<u8>, String> {
    let mut data = vec![0; size];
    let mut input = io::stdin().lock();
    input
        .read_exact(&mut data)
        .map_err(|e| format!("expected {size} bytes: {e}"))?;
    let mut extra = [0u8];
    if input.read(&mut extra).map_err(|e| e.to_string())? != 0 {
        return Err(format!("more than {size} bytes supplied"));
    }
    Ok(data)
}

fn parse_preset(values: &[String]) -> Result<Preset, String> {
    if values.len() > CONTROLS.len() {
        return Err("too many controls".into());
    }
    let mut pairs = Vec::with_capacity(values.len());
    for value in values {
        let (key, raw) = value.split_once('=').ok_or(USAGE)?;
        let numeric = raw
            .parse::<f64>()
            .map_err(|_| format!("invalid number for {key}"))?;
        pairs.push((key, numeric));
    }
    Preset::new(pairs).map_err(|err| format!("invalid preset: {err:?}"))
}

// No input files, interpreter or other executables required on the destination Mac.
fn self_test() -> Result<(), String> {
    let mut frame = [255, 0, 0, 47].repeat(16 * 16);
    let measured = measure_rgbx(16, 16, &frame).ok_or("measurement self-test failed")?;
    let channels = channel_clipping_rgbx(16, 16, &frame).ok_or("clipping self-test failed")?;
    if measured.dhash != 0 || channels.at_max_pct != [100., 0., 0.] {
        return Err("measurement self-test returned unexpected values".into());
    }
    let preset = parse_preset(&["saturation=-100".into()])?;
    Cpu.render_rgba(&mut frame, &preset)
        .map_err(|_| "render self-test failed")?;
    let (pixels, remainder) = frame.as_chunks::<4>();
    if !remainder.is_empty() || !pixels.iter().all(|pixel| *pixel == [127, 127, 127, 47]) {
        return Err("render self-test returned unexpected pixels".into());
    }
    writeln!(
        io::stdout().lock(),
        r#"{{"ok":true,"version":"{}","os":"{}","arch":"{}","checks":["measure","render"]}}"#,
        env!("CARGO_PKG_VERSION"),
        std::env::consts::OS,
        std::env::consts::ARCH,
    )
    .map_err(|e| e.to_string())
}

fn run() -> Result<(), String> {
    let args = std::env::args_os()
        .skip(1)
        .map(|v| v.into_string().map_err(|_| "invalid Unicode argument"))
        .collect::<Result<Vec<String>, _>>()?;
    if args == ["--self-test"] {
        return self_test();
    }
    let [op, w, h, settings @ ..] = args.as_slice() else {
        return Err(USAGE.into());
    };
    let width = w.parse::<usize>().map_err(|_| USAGE)?;
    let height = h.parse::<usize>().map_err(|_| USAGE)?;
    let count = width
        .checked_mul(height)
        .filter(|n| (1..=MAX_PIXELS).contains(n))
        .ok_or("expected 1 to 16777216 pixels")?;
    let result = match op.as_str() {
        "cube" if !settings.is_empty() => {
            let amount = match &settings[1..] {
                [] => 1.0,
                [flag, value] if flag == "--amount" => value
                    .parse::<f64>()
                    .ok()
                    .filter(|v| (0.0..=1.0).contains(v))
                    .ok_or("amount must be between 0 and 1")?,
                _ => return Err(USAGE.into()),
            };
            let len = settings[0].parse::<usize>().map_err(|_| USAGE)?;
            if len > capture_core::cube::MAX_BYTES {
                return Err("table too large".into());
            }
            let mut data = read_frame(count * 4 + len)?;
            let cube = capture_core::cube::Cube::decode(&data[..len]).ok_or("invalid 3D table")?;
            cube.render_rgba_with_amount(&mut data[len..], amount)
                .map_err(|_| "invalid frame")?;
            io::stdout()
                .write_all(&data[len..])
                .map_err(|e| e.to_string())?;
            return Ok(());
        }
        "render" => {
            let preset = parse_preset(settings)?;
            let mut data = read_frame(count * 4)?;
            Cpu.render_rgba(&mut data, &preset)
                .map_err(|err| format!("render failed: {err:?}"))?;
            data
        }
        "measure" if settings.is_empty() => {
            if !(16..=512).contains(&width) || !(16..=512).contains(&height) {
                return Err("measurement requires dimensions of 16 to 512 pixels".into());
            }
            let data = read_frame(count * 4)?;
            let m = measure_rgbx(width, height, &data).ok_or("invalid thumbnail")?;
            let clipping =
                channel_clipping_rgbx(width, height, &data).ok_or("invalid thumbnail")?;
            format!(
                concat!(
                    "{{\"version\":1,\"brightness\":{},\"sharpness\":{},",
                    "\"shadow_clip\":{},\"highlight_clip\":{},\"aspect\":{},",
                    "\"dhash\":\"{:016x}\",\"at_zero_pct\":{:?},\"at_max_pct\":{:?}}}\n"
                ),
                m.brightness,
                m.sharpness,
                m.shadow_clip,
                m.highlight_clip,
                m.aspect,
                m.dhash,
                clipping.at_zero_pct,
                clipping.at_max_pct
            )
            .into_bytes()
        }
        _ => return Err(USAGE.into()),
    };
    io::stdout()
        .lock()
        .write_all(&result)
        .map_err(|e| e.to_string())
}

fn main() -> ExitCode {
    match run() {
        Ok(()) => ExitCode::SUCCESS,
        Err(message) => {
            eprintln!("{message}");
            ExitCode::FAILURE
        }
    }
}
