//! Reference backend for tightly packed, unassociated sRGB RGBA8.
//! The host supplies decoded pixels. Work on a copy when the original is needed.
use crate::Preset;

#[derive(Debug, PartialEq, Eq)]
pub enum RenderError {
    MalformedBuffer,
    Unsupported(&'static str),
}

/// A backend must check the entire recipe before modifying the buffer.
/// Backends may support different controls and should reject unsupported edits.
pub trait RenderBackend {
    fn render_rgba(&self, pixels: &mut [u8], preset: &Preset) -> Result<(), RenderError>;
}

/// CPU reference for exposure and neutral-profile tonal adjustments.
/// No ICC conversion, spatial filters, decoding or per-frame heap allocation.
pub struct Cpu;

fn encode(value: f64) -> u8 {
    let x = value.clamp(0.0, 1.0);
    let encoded = if x <= 0.0031308 {
        x * 12.92
    } else {
        1.055 * x.powf(1.0 / 2.4) - 0.055
    };
    (255.0 * encoded).round() as u8
}

impl RenderBackend for Cpu {
    fn render_rgba(&self, pixels: &mut [u8], preset: &Preset) -> Result<(), RenderError> {
        let (rgba, remainder) = pixels.as_chunks_mut::<4>();
        if rgba.is_empty() || !remainder.is_empty() {
            return Err(RenderError::MalformedBuffer);
        }
        let (mut exposure, mut contrast, mut saturation) = (1.0, 1.0, 1.0);
        let (mut whites, mut blacks, mut shadows, mut highlights) = (0.0, 0.0, 0.0, 0.0);
        for (key, value) in preset.values() {
            match key {
                "exposure" => exposure = value.exp2(),
                "contrast" => contrast += value * 0.0065,
                "dehaze" => contrast += value * 0.0025,
                "saturation" => saturation += value / 100.0,
                "whites" => whites = value * 0.0022,
                "blacks" => blacks = value * 0.0022,
                "shadows" => shadows = value * 0.0035,
                "highlights" => highlights = value * 0.0035,
                _ => return Err(RenderError::Unsupported(key)),
            }
        }
        let linear: [f64; 256] = std::array::from_fn(|i| {
            let x = i as f64 / 255.0;
            let decoded = if x <= 0.04045 {
                x / 12.92
            } else {
                ((x + 0.055) / 1.055).powf(2.4)
            };
            decoded * exposure
        });
        // With no cross-channel or luminance-dependent edits, each possible input
        // byte has a single output. Pay the transfer-function cost once per level.
        if saturation == 1.0 && [whites, blacks, shadows, highlights] == [0.0; 4] {
            let table = linear.map(|v| encode((v - 0.5) * contrast + 0.5));
            for pixel in rgba {
                for channel in &mut pixel[..3] {
                    *channel = table[*channel as usize];
                }
            }
            return Ok(());
        }
        for pixel in rgba {
            let [r, g, b] = [pixel[0], pixel[1], pixel[2]].map(|v| linear[v as usize]);
            let luma = 0.2126 * r + 0.7152 * g + 0.0722 * b;
            let y = luma.clamp(0.0, 1.0);
            let inverse = 1.0 - y;
            let offset = blacks * inverse * inverse
                + whites * y * y
                + 4.0 * y * inverse * (shadows * inverse + highlights * y);
            for channel in &mut pixel[..3] {
                let v = (linear[*channel as usize] - luma) * saturation + luma;
                *channel = encode((v - 0.5) * contrast + 0.5 + offset);
            }
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn neutral_preserves_every_byte_and_alpha() {
        let mut ramp: Vec<u8> = (0..=255u8).flat_map(|i| [i, 255 - i, i / 2, i]).collect();
        let original = ramp.clone();
        Cpu.render_rgba(&mut ramp, &Preset::new([("exposure", 0.0)]).unwrap())
            .unwrap();
        assert_eq!(original, ramp);
    }

    #[test]
    fn rgb_table_preserves_alpha_and_matches_linear_math() {
        for ev in [-5.0, -0.75, 0.0, 0.25, 1.0, 5.0] {
            let preset = Preset::new([("exposure", ev), ("contrast", 10.0)]).unwrap();
            let mut pixels: Vec<u8> = (0..=255u8).flat_map(|v| [v, 255 - v, v / 2, v]).collect();
            let original = pixels.clone();
            Cpu.render_rgba(&mut pixels, &preset).unwrap();
            for (i, value) in original.into_iter().enumerate() {
                let x = f64::from(value) / 255.0;
                let light = if x <= 0.04045 {
                    x / 12.92
                } else {
                    ((x + 0.055) / 1.055).powf(2.4)
                };
                let expected = if i % 4 == 3 {
                    value
                } else {
                    encode((light * ev.exp2() - 0.5) * 1.065 + 0.5)
                };
                assert_eq!(pixels[i], expected);
            }
        }
    }

    #[test]
    fn monochrome_uses_linear_light() {
        let mut pixel = [255, 0, 0, 123];
        Cpu.render_rgba(&mut pixel, &Preset::new([("saturation", -100.0)]).unwrap())
            .unwrap();
        assert_eq!(pixel, [127, 127, 127, 123]);
        Cpu.render_rgba(&mut pixel, &Preset::new([("exposure", 1.0)]).unwrap())
            .unwrap();
        assert_eq!(pixel, [174, 174, 174, 123]);
    }

    #[test]
    fn no_partial_edits() {
        let mut pixel = [10, 20, 30, 255];
        let recipe = Preset::new([("exposure", 2.0), ("grain", 5.0)]).unwrap();
        assert_eq!(
            Cpu.render_rgba(&mut pixel, &recipe),
            Err(RenderError::Unsupported("grain"))
        );
        assert_eq!(pixel, [10, 20, 30, 255]);
        assert_eq!(
            Cpu.render_rgba(&mut pixel[..3], &recipe),
            Err(RenderError::MalformedBuffer)
        );
    }
}
