# Capture Core

Capture Core is a small toolkit for photo analysis, rendering and automation. The Rust library has zero third-party crates. The Python SDK uses only the standard library. Both work offline.

| I want to | Start here |
| --- | --- |
| Inspect, create or share a recipe or 3D LUT | [Exchange look recipes](PIXELS.md#exchange-look-recipes) |
| Try a photographic look | [Edit a preset](#your-first-preset) |
| Sort, filter, label and tag frames | [Run the rules tutorial](RULES.md) |
| Discover extensions or write a transform | [Explore the local registry](EXTENSIONS.md) |
| Measure exposure and sharpness or rank bursts | [Run the Rust benchmarks](ANALYSIS.md) |
| Process decoded pixels | [Use the CPU renderer](#portable-rendering) or [headless CLI and Python adapter](PIXELS.md) |
| Verify or resume a portable photo book | [Offline checks and transfers](PIXELS.md#verify-a-portable-book) |
| Read and write sidecar metadata | [XMP subset](XMP.md) |
| Compare a submitted model with a fixed baseline | [Evaluate a synthetic dataset](EXTENSIONS.md) |

Licensed under [Apache-2.0](LICENSE). This standalone toolkit does not include the Capture Once app or require access to a photo library.

## Install

**Python 3.9+.** The wheel holds the SDK and its examples. It has no Rust worker, so `pixels.render`, `pixels.measure` and `pixels.apply_cube` need one built from source.

```sh
python3 -m pip install https://github.com/il-figlio/capture-core/releases/download/v0.1.1/capture_core-0.1.1-py3-none-any.whl
python3 -m capture_core.registry
cargo build --release --locked --offline --bin capture-pixels
```

Run the last command in a checkout. Then pass `binary="target/release/capture-pixels"` in Python or `--binary` on the command line.

**Swift 5.9+.** Add `https://github.com/il-figlio/capture-core.git` at exact version `0.1.1` in Xcode or `Package.swift`, then link the `CaptureCore` product. It supports macOS 11+, iOS 13+ devices and arm64 simulators.

```swift
import CaptureCore

var rgba: [UInt8] = [128, 0, 255, 37]
try CaptureCore.renderRGBA(&rgba, exposure: 1, contrast: 0, saturation: 0)
```

## Your first preset

Copy [Soft Light](examples/soft-light.json), change one value and preview the request with Python 3.9+.

```sh
cp examples/soft-light.json examples/my-light.json
python3 sdk.py examples/my-light.json --entries 1 2
python3 -B -m unittest discover -s tests
```

Try raising exposure to 6. The SDK should tell you the allowed range. Change it back to 0.5 to get a valid preview. Every preset in this folder is automatically tested.

The command prints a dry-run request for a compatible batch host. The IDs are synthetic. It does not contact an app, open images, render pixels or persist changes. No camera, account, GPU or model required.

## The v1 contract

```json
{
  "version": 1,
  "kind": "preset",
  "params": { "exposure": 0.5, "shadows": 15 }
}
```

[The JSON Schema](preset-v1.schema.json) lists all 18 controls and inclusive ranges. Exposure uses stops, temperature uses kelvin, rotation uses degrees and profile amount uses a multiplier. Other controls use stored slider units. Omitted values stay absent. The batch preview starts from the neutral profile. It does not merge with a saved recipe.

- Send a UTF-8 JSON object of at most 16 KiB with unique keys and at least one control.
- Only finite numeric values in range are valid. Unknown fields, including target IDs, fail the whole preset. Version changes require explicit support.
- The SDK enforces byte and duplicate-key limits at parse time. JSON Schema describes the decoded document.
- The host supplies 1–500 positive entry IDs and validates the request again. A write requires a separate host decision.

## How preset validation works

```text
Rust control table ── schema.py ──► versioned JSON Schema
        │                                │
        ▼                                ▼
Rust Preset::new                  Python SDK + host validators
                                         │
JSON preset + host selection ─────────────► dry-run request
```

Rust callers can construct a validated preset with the standard library. No Rust toolchain is needed to use the Python SDK. The checked-in schema connects the two implementations. The SDK uses Python's JSON parser. The core never loads plugins.

```rust
use capture_core::Preset;

let preset = Preset::new([("shadows", 15.0), ("exposure", 0.5)]).unwrap();
assert_eq!(preset.values().next(), Some(("exposure", 0.5)));
```

## Portable rendering

The Rust `RenderBackend` trait accepts an in-memory RGBA8 buffer and a validated preset. The reference `Cpu` backend assumes straight alpha and sRGB. It converts the color channels to linear light, applies exposure, contrast, dehaze, saturation, whites, blacks, shadows and highlights, then encodes back to sRGB. Unsupported controls fail before any pixels change. The host supplies the decoded buffer and handles output.

```rust
use capture_core::{Preset, render::{Cpu, RenderBackend}};

let mut rgba = [255, 0, 0, 255];
let mono = Preset::new([("saturation", -100.0)]).unwrap();
Cpu.render_rgba(&mut rgba, &mono).unwrap();
assert_eq!(rgba, [127, 127, 127, 255]);
```

A valid preset can hold controls that a renderer does not support. Those renders fail and leave the pixels unchanged. Of the bundled presets, only Silver Mono renders here. Soft Light and Amber Hour use vibrance and need a host renderer.

| Preset controls | Rust `Cpu`, `capture-pixels`, `pixels.py` | Swift `CaptureCore` |
| --- | --- | --- |
| exposure, contrast, saturation | Yes | Yes |
| highlights, shadows, whites, blacks, dehaze | Yes | No |
| vibrance, clarity, texture, sharpen, grain, vignette | No | No |
| temperature, tint, rotation, profile_amount | No | No |
| 3D LUT with strength (not a preset control) | Yes | No |

Use this implementation for portable experiments. It does not support raw file decoding, ICC profile conversion, spatial filters or parity with a particular GPU pipeline.

## Work on the library

Run `sh check.sh` from this directory with Rust (tested on 1.89), Cargo, rustfmt, Clippy and Python 3.9+ on your PATH. Checks run offline. Run `python3 schema.py` after changing control definitions and review the schema diff. See [Contributing](CONTRIBUTING.md) for starter tasks.

## Offline editorial planning

Run `python3 -B editorial.py --rows examples/rules/frames.json --collection Demo --format carousel`. The [Capture Core agent skill](.agents/skills/capture-core/SKILL.md) covers the SDK, row contract, rules and validated reordering. Inputs are pre-scoped metadata. Output is a draft with no photos, notes, paths or GPS. Names, capture days and IDs can still identify work. Keep plans local unless sharing is authorized.

[Import a 3D .cube LUT](PIXELS.md#display-referred-3d-luts) offline and apply it to sRGB pixels in Rust or Python. The runtime includes a synthetic channel swap for calibration.

## Refresh a folder index

Use `reconcile.match(previous, observed)` to plan changes from two metadata lists. The host verifies that both snapshots cover the same folder and volume before calling. The matcher never opens files or modifies the inputs.

```python
from capture_core import reconcile

frame = dict(path="A.jpg", inode="7", birth=(10.0).hex(), size=128, mtime_ns=50, links=1)
plan = reconcile.match([dict(frame, id=4, active=True)], [dict(frame, path="Trip/A.jpg")])
assert plan["move"] == {4: "Trip/A.jpg"}
```

Use relative POSIX paths, positive decimal inode strings, birth times from `float.hex()` (empty string if unavailable), byte sizes, modification times in nanoseconds and positive link counts. Previous rows also need distinct positive integer IDs and boolean active flags. Observed paths must be unique.

The `keep`, `move` and `restore` maps associate existing IDs with current paths. The host assigns new IDs for `add` paths and preserves history for `retire` IDs. Matches require identical inode, birth, size and modification time. Active rows take precedence at the same path. Cross-path matches also require a known birth time, one link and a unique match in both lists. Metadata alone cannot prove byte equality. Verify content separately when required.

For content verification, the host supplies a lowercase 64-character hexadecimal `sha256` on each active and observed row. When any row has a digest, the matcher rejects missing or malformed digests on current files and requires both metadata and digest equality. Retired rows with no recorded digest cannot be restored against a hashed file. An identical digest on a different inode cannot transfer edits by itself. The host must retain the verification mode across calls and verify the bytes it uses for rendering.
