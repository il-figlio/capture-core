# Thumbnail analysis

The Rust library accepts decoded sRGB thumbnails and produces review suggestions using the standard library. It has no file, model, network or catalog dependency.

## Measurement

Call `analysis::measure_rgbx(width, height, pixels)` with a tightly packed, oriented thumbnail. Each pixel has four bytes in red, green, blue, unused order. Both dimensions must be between 16 and 512 inclusive. The function returns `None` for invalid dimensions or buffer length. The host owns decoding, scaling, orientation and color conversion.

Integer luminance uses weights 54, 183 and 19 divided by 256, rounded to nearest. Brightness is mean luminance. Shadow and highlight clipping are percentages at or below 4 and at or above 251 respectively. Sharpness is mean squared four-neighbor Laplacian over the interior. A 9 by 8 grid yields a 64-bit horizontal difference hash, comparing cell means with exact integer cross-products. A three-line buffer keeps working memory independent of image height.

## Ranking

1. Call `Metrics::for_review()` to round measurements to four decimals. Use the digest of the encoded preview as `Frame::preview_hash`. A placeholder shared by every frame would mark every pair identical.
2. Partition frames by camera, volume, folder and timestamp offset in the host. Exclude missing timestamps or camera identities. Pass timestamps in microseconds on one timeline per stream.
3. Use `rank_stream` on each stream. It orders frames by time then ID and compares each frame with the first frame of recent groups, newest group first. The maximum span is 10 seconds and the maximum gap is 2 seconds. Exact preview matches qualify directly. Other matches require sufficient detail, compatible aspect and brightness, and a hash distance of at most 18.
4. Results are sorted by entry ID. Each multi-frame burst keeps the ID of its earliest frame. A non-rejected frame with the highest quality wins, with lower ID breaking ties. Singletons and all-rejected groups have no keeper. A suggestion never changes a file or saved label.

`Frame::similar` also supports a distance of 5 for a pairwise near-duplicate comparison. Full-library similarity counts and cross-stream indexing remain host concerns.

Time complexity is O(n log n + n × a) for n frames and at most a = 512 simultaneously active groups. Memory use is O(n). Duplicate IDs, invalid metrics or excessive active groups return an error for the entire stream. If a stream exceeds the budget, retain the host result. Splitting in the middle of a burst can change its grouping.

## Reproduce the benchmark

```sh
cargo test --locked --offline analysis
cargo run --release --locked --offline --example analysis
```

A sample release run on Apple M5 Max with Rust 1.89 measured the following milliseconds per batch. Each case had one warm-up and 21 timed runs. The table reports the median and nearest-rank p95.

| Frames | Measure median | Measure p95 | Rank median | Rank p95 |
| ---: | ---: | ---: | ---: | ---: |
| 1,000 | 4.679 | 5.465 | 0.038 | 0.041 |
| 10,000 | 44.503 | 45.076 | 0.519 | 0.610 |
| 100,000 | 448.136 | 456.042 | 7.290 | 8.442 |

The measurement benchmark cycles through 256 in-memory synthetic 64 × 48 RGBX rasters. Ranking uses shuffled, premeasured groups of five with one rejected frame every seven entries. The benchmark process reached 23,330,816 bytes peak RSS under macOS `/usr/bin/time -l`. That includes input generation, signal buffers and ranking output.

These timings exclude file access, image decoding, resizing, metadata, global duplicate matching and host integration. They do not establish a desktop speedup. Compare on identical decoded inputs and verify matching results before replacing any host implementation.

Run `cargo run --locked --offline --example analysis -- --fixture` to emit 250 synthetic comparison records for adapter validation. This testing output is internal to the example and can change with the fixtures.
