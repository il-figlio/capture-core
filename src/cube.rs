//! Trilinear interpolation of compiled, display-referred RGB tables on straight sRGB pixels.
use crate::render::RenderError;

pub const MAX_BYTES: usize = 32 + 16 * 65 * 65 * 65;

pub struct Cube {
    size: usize,
    low: [f32; 3],
    scale: [f32; 3],
    rows: Vec<[f32; 3]>,
}

impl Cube {
    /// Decode the CCL1 layout produced by cube.py. Validate the entire table before rendering.
    pub fn decode(data: &[u8]) -> Option<Self> {
        if data.get(..4)? != b"CCL1" {
            return None;
        }
        let size = u32::from_le_bytes(data.get(4..8)?.try_into().ok()?) as usize;
        if !(2..=65).contains(&size) || data.len() != 32 + 16 * size.pow(3) {
            return None;
        }
        let mut values = data[8..]
            .as_chunks::<4>()
            .0
            .iter()
            .copied()
            .map(f32::from_le_bytes);
        let mut triple = || -> Option<[f32; 3]> {
            let v = [values.next()?, values.next()?, values.next()?];
            v.iter().all(|x| (-16.0..=16.0).contains(x)).then_some(v)
        };
        let low = triple()?;
        let high = triple()?;
        let mut scale = [0.; 3];
        for i in 0..3 {
            if high[i] - low[i] < 1e-5 {
                return None;
            }
            scale[i] = (size - 1) as f32 / (high[i] - low[i]);
        }
        let mut rows = Vec::with_capacity(size.pow(3));
        for _ in 0..size.pow(3) {
            let rgb = [values.next()?, values.next()?, values.next()?];
            if values.next()? != 1. || !rgb.iter().all(|x| (-16.0..=16.0).contains(x)) {
                return None;
            }
            rows.push(rgb);
        }
        Some(Self {
            size,
            low,
            scale,
            rows,
        })
    }

    pub fn render_rgba(&self, pixels: &mut [u8]) -> Result<(), RenderError> {
        self.render_rgba_with_amount(pixels, 1.0)
    }

    /// Blend the table result with straight, encoded sRGB before clipping. Alpha is untouched.
    pub fn render_rgba_with_amount(
        &self,
        pixels: &mut [u8],
        amount: f64,
    ) -> Result<(), RenderError> {
        if !(0.0..=1.0).contains(&amount) {
            return Err(RenderError::Unsupported("lut_amount"));
        }
        if pixels.is_empty() || !pixels.len().is_multiple_of(4) {
            return Err(RenderError::MalformedBuffer);
        }
        let amount = amount as f32;
        if amount == 0.0 {
            return Ok(());
        }
        let n = self.size;
        let axis = |i: usize, byte: u8| {
            let t = ((byte as f32 / 255. - self.low[i]) * self.scale[i]).clamp(0., (n - 1) as f32);
            let idx = (t as usize).min(n - 2);
            (idx, t - idx as f32)
        };
        let lerp = |a: f32, b: f32, t: f32| a + (b - a) * t;
        for px in pixels.as_chunks_mut::<4>().0 {
            let (r, x) = axis(0, px[0]);
            let (g, y) = axis(1, px[1]);
            let (b, z) = axis(2, px[2]);
            let base = r + n * (g + n * b);
            for (i, out) in px[..3].iter_mut().enumerate() {
                let row = |j: usize| lerp(self.rows[j][i], self.rows[j + 1][i], x);
                let plane = |j: usize| lerp(row(j), row(j + n), y);
                let mapped = lerp(plane(base), plane(base + n * n), z);
                let value = if amount == 1.0 {
                    mapped
                } else {
                    lerp(*out as f32 / 255., mapped, amount)
                };
                *out = (255. * value.clamp(0., 1.)).round() as u8;
            }
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn corners_and_midpoints() {
        let mut data = b"CCL1".to_vec();
        data.extend(2u32.to_le_bytes());
        for v in [0f32, 0., 0., 1., 1., 1.] {
            data.extend(v.to_le_bytes());
        }
        for i in 0..8 {
            for v in [(i >> 2) as f32, ((i >> 1) & 1) as f32, (i & 1) as f32, 1.] {
                data.extend(v.to_le_bytes());
            }
        }
        let cube = Cube::decode(&data).unwrap();
        let mut rgba = [255, 0, 0, 13, 51, 80, 133, 255];
        let original = rgba;
        for invalid in [-0.01, 1.000000001, f64::NAN, f64::INFINITY] {
            assert!(cube.render_rgba_with_amount(&mut rgba, invalid).is_err());
            assert_eq!(rgba, original);
        }
        assert!(cube.render_rgba_with_amount(&mut rgba[..7], 0.0).is_err());
        cube.render_rgba_with_amount(&mut rgba, 0.0).unwrap();
        assert_eq!(rgba, original);
        cube.render_rgba_with_amount(&mut rgba, 0.5).unwrap();
        assert_eq!(rgba, [128, 0, 128, 13, 92, 80, 92, 255]);
        rgba = original;
        assert!(cube.render_rgba(&mut rgba[..7]).is_err());
        cube.render_rgba(&mut rgba).unwrap();
        assert_eq!(rgba, [0, 0, 255, 13, 133, 80, 51, 255]);
        for length in 0..data.len() {
            assert!(Cube::decode(&data[..length]).is_none());
        }
        data[48..52].copy_from_slice(&f32::NAN.to_le_bytes());
        assert!(Cube::decode(&data).is_none());
    }
}
