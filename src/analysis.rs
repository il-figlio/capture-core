//! Reproducible thumbnail measurements and review suggestions.
//! The caller handles decoding, orientation, color conversion and stream partitioning.

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Metrics {
    pub brightness: f64,
    pub sharpness: f64,
    pub shadow_clip: f64,
    pub highlight_clip: f64,
    pub aspect: f64,
    pub dhash: u64,
}

/// Percentages of pixels at the exact 8-bit endpoints, in red, green, blue order.
/// A clipped color channel can occur at a perfectly ordinary luminance.
/// These measurements describe the thumbnail and do not establish raw sensor clipping.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct ChannelClipping {
    pub at_zero_pct: [f64; 3],
    pub at_max_pct: [f64; 3],
}

impl ChannelClipping {
    /// The largest black and white percentages, independently across RGB.
    pub fn worst_channel_pct(self) -> (f64, f64) {
        (
            self.at_zero_pct.into_iter().fold(0.0, f64::max),
            self.at_max_pct.into_iter().fold(0.0, f64::max),
        )
    }
}

fn valid_rgbx(width: usize, height: usize, pixels: &[u8]) -> bool {
    (16..=512).contains(&width)
        && (16..=512).contains(&height)
        && pixels.len() == width * height * 4
}

/// Optional color diagnostic for the same sRGB thumbnail as [`measure_rgbx`].
/// Counts code values 0 and 255 before any conversion to luminance. The fourth
/// byte is ignored. No rank, exposure score or rejection flag is changed.
pub fn channel_clipping_rgbx(
    width: usize,
    height: usize,
    pixels: &[u8],
) -> Option<ChannelClipping> {
    if !valid_rgbx(width, height, pixels) {
        return None;
    }
    let mut low = [0_u32; 3];
    let mut high = [0_u32; 3];
    for pixel in pixels.as_chunks::<4>().0 {
        for channel in 0..3 {
            low[channel] += u32::from(pixel[channel] == 0);
            high[channel] += u32::from(pixel[channel] == 255);
        }
    }
    let percentage = |n| f64::from(n) * 100.0 / (width * height) as f64;
    Some(ChannelClipping {
        at_zero_pct: low.map(percentage),
        at_max_pct: high.map(percentage),
    })
}

/// Measure an oriented, tightly packed sRGB thumbnail (R, G, B, ignored).
/// Reject malformed rasters before calculating offsets or reading pixels.
pub fn measure_rgbx(width: usize, height: usize, pixels: &[u8]) -> Option<Metrics> {
    if !valid_rgbx(width, height, pixels) {
        return None;
    }
    let mut sums = [0_u64; 72];
    let mut sizes = [0_u64; 72];
    let mut columns = [0; 512];
    for (x, bin) in columns[..width].iter_mut().enumerate() {
        *bin = x * 9 / width;
    }
    let mut lines = [[0_i32; 512]; 3];
    let (mut low, mut high, mut energy) = (0_u32, 0_u32, 0_u64);
    for (y, row) in pixels.chunks_exact(width * 4).enumerate() {
        let start = (y * 8 / height) * 9;
        for (x, p) in row.as_chunks::<4>().0.iter().enumerate() {
            let luma =
                (54 * i32::from(p[0]) + 183 * i32::from(p[1]) + 19 * i32::from(p[2]) + 128) >> 8;
            lines[y % 3][x] = luma;
            low += u32::from(luma <= 4);
            high += u32::from(luma >= 251);
            sums[start + columns[x]] += luma as u64;
            sizes[start + columns[x]] += 1;
        }
        if y >= 2 {
            let mid = &lines[(y - 1) % 3];
            let prev = &lines[(y - 2) % 3];
            let next = &lines[y % 3];
            for x in 1..width - 1 {
                let lap = 4 * mid[x] - mid[x - 1] - mid[x + 1] - prev[x] - next[x];
                energy += (lap * lap) as u64;
            }
        }
    }
    let mut dhash = 0;
    for i in 0..72 {
        if i % 9 != 8 {
            let darker = sums[i] * sizes[i + 1] > sums[i + 1] * sizes[i];
            dhash = (dhash << 1) | u64::from(darker);
        }
    }
    let count = (width * height) as f64;
    Some(Metrics {
        brightness: sums.iter().sum::<u64>() as f64 / count,
        sharpness: energy as f64 / ((width - 2) * (height - 2)) as f64,
        shadow_clip: 100.0 * f64::from(low) / count,
        highlight_clip: 100.0 * f64::from(high) / count,
        aspect: width as f64 / height as f64,
        dhash,
    })
}

// Match decimal rounding even when the multiplication itself rounds to a halfway point.
fn rounded(value: f64, scale: f64) -> f64 {
    let scaled = value * scale;
    let nearest = if scaled.fract().abs() == 0.5 {
        let residual = value.mul_add(scale, -scaled);
        if residual > 0.0 {
            scaled.ceil()
        } else if residual < 0.0 {
            scaled.floor()
        } else {
            scaled.round_ties_even()
        }
    } else {
        scaled.round()
    };
    if nearest == 0.0 {
        0.0
    } else {
        nearest / scale
    }
}

impl Metrics {
    /// Convert raw measurements to the four-decimal review representation.
    pub fn for_review(self) -> Self {
        Self {
            brightness: rounded(self.brightness, 10000.0),
            sharpness: rounded(self.sharpness, 10000.0),
            shadow_clip: rounded(self.shadow_clip, 10000.0),
            highlight_clip: rounded(self.highlight_clip, 10000.0),
            aspect: rounded(self.aspect, 10000.0),
            dhash: self.dhash,
        }
    }

    /// Score detail and penalize clipping and exposure extremes.
    pub fn quality(&self) -> f64 {
        rounded(
            10.0 * self.sharpness.ln_1p()
                - 0.6 * self.shadow_clip
                - 0.6 * self.highlight_clip
                - (1.0 / 12.0) * (self.brightness - 128.0).abs(),
            1000.0,
        )
    }

    fn valid(&self) -> bool {
        (0.0..=255.0).contains(&self.brightness)
            && (0.0..=1_040_400.0).contains(&self.sharpness)
            && (0.0..=100.0).contains(&self.shadow_clip)
            && (0.0..=100.0).contains(&self.highlight_clip)
            && self.aspect > 0.0
            && self.aspect.is_finite()
    }
}

#[derive(Clone, Copy, Debug)]
pub struct Frame {
    pub id: u64,
    pub timestamp_us: i64,
    pub rejected: bool,
    /// Digest of the encoded preview. Equal digests are exact matches.
    pub preview_hash: [u8; 32],
    /// Use Metrics::for_review() on fresh measurements before ranking.
    pub metrics: Metrics,
}

impl Frame {
    /// Compare to a group anchor. Use distance 5 for near duplicates or 18 for bursts.
    pub fn similar(&self, anchor: &Self, distance: u32) -> bool {
        let (a, b) = (self.metrics, anchor.metrics);
        self.preview_hash == anchor.preview_hash
            || (a.sharpness.min(b.sharpness) >= 2.0
                && (a.brightness - b.brightness).abs() <= 20.0
                && (a.aspect / b.aspect - 1.0).abs() <= 0.06
                && (a.dhash ^ b.dhash).count_ones() <= distance)
    }
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Ranked {
    pub id: u64,
    pub quality: f64,
    pub rejected: bool,
    pub burst_id: Option<u64>,
    pub burst_rank: usize,
    pub burst_size: usize,
    pub keeper: bool,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum RankError {
    InvalidMetrics(u64),
    DuplicateId(u64),
    TooManyActiveGroups,
}

/// Rank one volume/folder/camera/time-zone stream. Results are ordered by ID.
/// Exceeding the active group budget fails the entire call without dropping frames.
pub fn rank_stream(frames: &[Frame]) -> Result<Vec<Ranked>, RankError> {
    let mut ordered: Vec<_> = frames.iter().collect();
    ordered.sort_unstable_by_key(|f| f.id);
    for pair in ordered.windows(2) {
        if pair[0].id == pair[1].id {
            return Err(RankError::DuplicateId(pair[0].id));
        }
    }
    ordered.sort_unstable_by_key(|f| (f.timestamp_us, f.id));
    let mut active: Vec<(&Frame, i64)> = Vec::new();
    let mut out = Vec::with_capacity(frames.len());
    for frame in ordered {
        if !frame.metrics.valid() {
            return Err(RankError::InvalidMetrics(frame.id));
        }
        let now = frame.timestamp_us;
        active.retain(|(anchor, last)| {
            now.abs_diff(anchor.timestamp_us) <= 10_000_000 && now.abs_diff(*last) <= 2_000_000
        });
        let first = if let Some((anchor, last)) =
            active.iter_mut().rev().find(|(a, _)| frame.similar(a, 18))
        {
            *last = now;
            anchor.id
        } else {
            if active.len() == 512 {
                return Err(RankError::TooManyActiveGroups);
            }
            active.push((frame, now));
            frame.id
        };
        out.push(Ranked {
            id: frame.id,
            quality: frame.metrics.quality(),
            rejected: frame.rejected,
            burst_id: Some(first),
            burst_rank: 1,
            burst_size: 1,
            keeper: false,
        });
    }
    out.sort_unstable_by(|a, b| {
        a.burst_id
            .cmp(&b.burst_id)
            .then_with(|| a.rejected.cmp(&b.rejected))
            .then_with(|| b.quality.total_cmp(&a.quality))
            .then_with(|| a.id.cmp(&b.id))
    });
    for group in out.chunk_by_mut(|a, b| a.burst_id == b.burst_id) {
        let size = group.len();
        if size == 1 {
            group[0].burst_id = None;
            continue;
        }
        for (i, frame) in group.iter_mut().enumerate() {
            frame.burst_rank = i + 1;
            frame.burst_size = size;
            frame.keeper = i == 0 && !frame.rejected;
        }
    }
    out.sort_unstable_by_key(|f| f.id);
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rgb_endpoints_reveal_color_clipping_hidden_by_luminance() {
        let pixels = [
            255, 128, 1, 0, 255, 0, 254, 255, 1, 0, 255, 0, 0, 0, 128, 255,
        ]
        .repeat(64);
        let colors = channel_clipping_rgbx(16, 16, &pixels).unwrap();
        assert_eq!(colors.at_zero_pct, [25.0, 75.0, 0.0]);
        assert_eq!(colors.at_max_pct, [50.0, 0.0, 25.0]);
        assert_eq!(colors.worst_channel_pct(), (75.0, 50.0));
        let metrics = measure_rgbx(16, 16, &pixels).unwrap();
        assert_eq!((metrics.shadow_clip, metrics.highlight_clip), (0.0, 0.0));
    }

    #[test]
    fn rgb_endpoints_are_strict_and_bounded() {
        let pixels = [1, 254, 127, 255].repeat(256);
        let colors = channel_clipping_rgbx(16, 16, &pixels).unwrap();
        assert_eq!(colors.worst_channel_pct(), (0.0, 0.0));
        assert_eq!(channel_clipping_rgbx(16, 16, &pixels[1..]), None);
        assert_eq!(channel_clipping_rgbx(usize::MAX, 16, &[]), None);
        assert_eq!(channel_clipping_rgbx(0, 0, &[]), None);
    }

    fn frame(id: u64, second: i64) -> Frame {
        let mut preview_hash = [0; 32];
        preview_hash[..8].copy_from_slice(&id.to_le_bytes());
        Frame {
            id,
            timestamp_us: second * 1_000_000,
            rejected: false,
            preview_hash,
            metrics: Metrics {
                brightness: 128.0,
                sharpness: 20.0,
                shadow_clip: 1.0,
                highlight_clip: 1.0,
                aspect: 1.5,
                dhash: 0,
            },
        }
    }

    #[test]
    fn thumbnail_bounds_and_flat_colors() {
        assert_eq!(measure_rgbx(usize::MAX, 512, &[]), None);
        assert_eq!(measure_rgbx(16, 16, &[0; 1023]), None);
        for (value, low, high) in [
            (4, 100.0, 0.0),
            (5, 0.0, 0.0),
            (250, 0.0, 0.0),
            (251, 0.0, 100.0),
        ] {
            let metrics = measure_rgbx(16, 16, &[value; 1024]).unwrap();
            assert_eq!(
                (metrics.brightness, metrics.sharpness, metrics.dhash),
                (f64::from(value), 0.0, 0)
            );
            assert_eq!((metrics.shadow_clip, metrics.highlight_clip), (low, high));
        }
        let red = [255, 0, 0, 0].repeat(256);
        assert_eq!(measure_rgbx(16, 16, &red).unwrap().brightness, 54.0);
    }

    #[test]
    fn edges_and_uneven_bins() {
        let gradient: Vec<_> = (0..19 * 17)
            .flat_map(|i| [255 - (i % 19) as u8; 4])
            .collect();
        let m = measure_rgbx(19, 17, &gradient).unwrap();
        assert_eq!((m.dhash, m.sharpness, m.brightness), (u64::MAX, 0.0, 246.0));
        let checker: Vec<_> = (0..512 * 512)
            .flat_map(|i| [if (i / 512 + i % 512) % 2 == 0 { 255 } else { 0 }; 4])
            .collect();
        let m = measure_rgbx(512, 512, &checker).unwrap();
        assert_eq!(
            (m.sharpness, m.brightness, m.shadow_clip, m.highlight_clip),
            (1_040_400.0, 127.5, 50.0, 50.0)
        );
    }

    #[test]
    fn ties_rejects_and_gaps() {
        let mut sharp = frame(4, 2);
        sharp.metrics.sharpness = 1000.0;
        sharp.rejected = true;
        let result =
            rank_stream(&[frame(1, 1), sharp, frame(2, 0), frame(3, 15), frame(5, 16)]).unwrap();
        assert_eq!(result[0].quality, 29.245);
        assert_eq!(result[0].burst_id, Some(2));
        assert_eq!(result[3].burst_rank, 3);
        assert_eq!(
            result
                .iter()
                .filter(|r| r.keeper)
                .map(|r| r.id)
                .collect::<Vec<_>>(),
            [1, 3]
        );
        assert!(!rank_stream(&[sharp, Frame { id: 5, ..sharp }])
            .unwrap()
            .iter()
            .any(|r| r.keeper));
    }

    #[test]
    fn hash_thresholds_and_exact_matches() {
        let first = frame(1, 0);
        let mut other = frame(2, 0);
        other.metrics.dhash = 63;
        assert!(!other.similar(&first, 5));
        assert!(other.similar(&first, 18));
        other.metrics.sharpness = 0.0;
        assert!(!other.similar(&first, 18));
        other.preview_hash = first.preview_hash;
        assert!(other.similar(&first, 5));
    }

    #[test]
    fn time_windows_and_invalid_streams() {
        let mut batch: Vec<_> = (0..7).map(|i| frame(i, i as i64 * 2)).collect();
        let ranked = rank_stream(&batch).unwrap();
        assert_eq!((ranked[0].burst_size, ranked[6].burst_id), (6, None));
        batch[1].metrics.brightness = f64::NAN;
        assert_eq!(rank_stream(&batch), Err(RankError::InvalidMetrics(1)));
        assert_eq!(
            rank_stream(&[batch[0], batch[0]]),
            Err(RankError::DuplicateId(0))
        );
        let crowded: Vec<_> = (0..513)
            .map(|i| {
                let mut row = frame(i, 0);
                row.metrics.sharpness = 0.0;
                row
            })
            .collect();
        assert_eq!(rank_stream(&crowded), Err(RankError::TooManyActiveGroups));
    }
}
