//! Portable recipe controls, analysis and rendering over in-memory pixels.
//!
//! ```
//! use capture_core::Preset;
//! let preset = Preset::new([("shadows", 12.0), ("exposure", -0.25)])?;
//! assert_eq!(preset.values().next(), Some(("exposure", -0.25)));
//! # Ok::<(), capture_core::InvalidPreset>(())
//! ```
#![forbid(unsafe_code)]

pub mod analysis;
pub mod cube;
pub mod render;

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Control {
    pub name: &'static str,
    pub min: f64,
    pub max: f64,
}

const fn control(name: &'static str, min: f64, max: f64) -> Control {
    Control { name, min, max }
}

/// Inclusive bounds in stored recipe units. Order defines canonical output.
pub const CONTROLS: &[Control] = &[
    control("exposure", -5.0, 5.0),
    control("contrast", -100.0, 100.0),
    control("highlights", -100.0, 100.0),
    control("shadows", -100.0, 100.0),
    control("whites", -100.0, 100.0),
    control("blacks", -100.0, 100.0),
    control("saturation", -100.0, 100.0),
    control("vibrance", -100.0, 100.0),
    control("clarity", -100.0, 100.0),
    control("temperature", 2000.0, 50000.0),
    control("tint", -150.0, 150.0),
    control("rotation", -45.0, 45.0),
    control("profile_amount", 0.0, 2.0),
    control("grain", 0.0, 100.0),
    control("dehaze", -100.0, 100.0),
    control("texture", -100.0, 100.0),
    control("sharpen", 0.0, 100.0),
    control("vignette", -100.0, 100.0),
];

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum InvalidPreset {
    Empty,
    UnknownControl,
    Duplicate(&'static str),
    OutOfRange(&'static str),
}

/// Validated sparse settings. Construction and iteration use no heap allocations.
#[derive(Debug, Clone, PartialEq)]
pub struct Preset([Option<f64>; CONTROLS.len()]);

impl Preset {
    pub fn new<'a>(
        values: impl IntoIterator<Item = (&'a str, f64)>,
    ) -> Result<Self, InvalidPreset> {
        let mut result = Self([None; CONTROLS.len()]);
        for (name, value) in values {
            let i = CONTROLS
                .iter()
                .position(|c| c.name == name)
                .ok_or(InvalidPreset::UnknownControl)?;
            let c = CONTROLS[i];
            if !(c.min..=c.max).contains(&value) {
                return Err(InvalidPreset::OutOfRange(c.name));
            }
            if result.0[i].replace(value).is_some() {
                return Err(InvalidPreset::Duplicate(c.name));
            }
        }
        if result.0.iter().all(Option::is_none) {
            return Err(InvalidPreset::Empty);
        }
        Ok(result)
    }

    pub fn values(&self) -> impl Iterator<Item = (&'static str, f64)> + '_ {
        CONTROLS
            .iter()
            .zip(&self.0)
            .filter_map(|(control, value)| value.map(|v| (control.name, v)))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn boundaries_and_invalid_numbers() {
        for c in CONTROLS {
            for value in [c.min, c.max] {
                assert_eq!(
                    Preset::new([(c.name, value)]).unwrap().values().next(),
                    Some((c.name, value))
                );
            }
            for value in [
                c.min - 0.01,
                c.max + 0.01,
                f64::NAN,
                f64::INFINITY,
                f64::NEG_INFINITY,
            ] {
                assert_eq!(
                    Preset::new([(c.name, value)]),
                    Err(InvalidPreset::OutOfRange(c.name))
                );
            }
        }
    }

    #[test]
    fn rejects_partial_failures() {
        assert_eq!(Preset::new([]), Err(InvalidPreset::Empty));
        assert_eq!(
            Preset::new([("grain", 0.0), ("path", 1.0)]),
            Err(InvalidPreset::UnknownControl)
        );
        assert_eq!(
            Preset::new([("grain", 0.0), ("grain", 1.0)]),
            Err(InvalidPreset::Duplicate("grain"))
        );
    }

    #[test]
    fn canonical_order_and_unique_names() {
        let all = Preset::new(CONTROLS.iter().rev().map(|c| (c.name, c.max))).unwrap();
        assert!(all.values().eq(CONTROLS.iter().map(|c| (c.name, c.max))));
    }
}
