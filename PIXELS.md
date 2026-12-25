# Headless rendering and measurements

The Rust executable has no third-party crates. It reads one frame from stdin and writes a frame or a JSON measurement to stdout. It does not open input files, consult sidecars, launch a desktop application or write a catalog.

## Installed runtime

### First check on a Mac

Use a trusted build for your operating system and CPU. Open Terminal in the standalone `capture_core` directory. In the Mac app this is the direct child of `Runtime` alongside `CaptureOnce`. For example, with the app installed in Applications, run the following commands.

```sh
cd "/Applications/Capture Once.app/Contents/Resources/Runtime/capture_core" && ./bin/capture-pixels --self-test
```

For an extracted archive, change to its `capture_core` directory and run the same worker command. It checks measurement and monochrome rendering on synthetic pixels, including alpha preservation. Expect exit status zero and JSON with `ok` true, the Core version, operating system and compiled architecture. This check needs no Python, SQLite, Rust toolchain, photos or network. It does not verify the package inventory or the SDK.

The worker's minimum macOS version depends on the build. The default Apple silicon build tested here targets macOS 11.0. The desktop app and your Python distribution can require newer systems. Use the build for your architecture. From a build Mac, inspect the worker's `LC_BUILD_VERSION` with `otool -l bin/capture-pixels` and record `minos` with the release.

### Full SDK check

Use Python 3.9 or later with its standard library for the SDK and Python commands. Standalone Core requires no SQLite version or additional packages. The Capture Once catalog has separate requirements. On macOS the [Apple development tools' python3 command](https://docs.python.org/3/using/mac.html) can exist at `/usr/bin/python3` without a usable interpreter. If you have no Python installation, the native check above still works. If the host distribution includes a private Python, use its quoted executable path in place of `python3`. Otherwise, use an existing compatible interpreter or [Python for macOS](https://www.python.org/downloads/macos/).

The first command below checks the installation and runs the bundled worker. The second measures a synthetic red frame. Expect `self_test.ok` to be true and `at_max_pct` to be `[100, 0, 0]`.

```sh
python3 -I -B -S distribution.py --self-test
python3 -I -B -S -c 'import sys; sys.stdout.buffer.write(bytes([255,0,0,123])*256)' | python3 -I -B -S pixels.py measure 16 16
```

You can run the installed scripts from any working directory. Set `core` to the full path to the trusted standalone `capture_core` directory. For example, `python3 -I -B -S "$core/registry.py" --evaluate detail-first mini-review` uses only synthetic inputs from that installation. Isolated mode ignores `PYTHONPATH` and the caller’s working directory for module lookup. File arguments still resolve relative to the working directory.

The [Python binding](#standard-library-python-binding) automatically uses the installed worker. Keep outputs outside the installation so its checksum inventory stays intact. For metadata-only automation, follow [the rules tutorial](RULES.md).

## Build from a source checkout

The following steps require the Rust toolchain and repository sources.

```sh
cargo build --offline --locked --bin capture-pixels
python3 -B -m unittest discover -s tests -p test_pixels.py -v
```

## Try a synthetic chart

Run from the repository root. Use binary-safe pipes. These examples generate a solid red 16 × 16 pixel frame with alpha 123. The first measures it as supplied, the second converts it to monochrome before measuring.

```sh
red_frame() {
    python3 -c 'import sys; sys.stdout.buffer.write(bytes([255,0,0,123])*256)'
}
red_frame | target/debug/capture-pixels measure 16 16
red_frame | target/debug/capture-pixels render 16 16 saturation=-100 | target/debug/capture-pixels measure 16 16
red_frame | python3 -B pixels.py render 16 16 --preset examples/silver-mono.json | python3 -B pixels.py measure 16 16
```

For the first command, red is at its maximum for 100 percent of pixels while the luminance highlight clipping percentage is zero. The second command yields brightness 127 and an all-zero difference hash. The third uses additional contrast and tonal settings from the bundled preset.

## Stream contract

- Supply an oriented, tightly packed, row-major, 8-bit sRGB frame with exactly four bytes per pixel. The caller decodes, resizes and color-converts. Encoded JPEG, PNG and RAW files are unsupported. Close stdin at the end of the frame.
- `capture-pixels render WIDTH HEIGHT CONTROL=NUMBER ...` applies one validated numeric recipe to straight-alpha RGBA bytes and emits the same number of bytes. The limit is 16,777,216 pixels (64 MiB input). Accepts exposure, contrast, dehaze, saturation, blacks, whites, shadows and highlights in [stored control units](preset-v1.schema.json). Unknown, repeated, unsupported and out-of-range edits fail as a unit.
- `capture-pixels measure WIDTH HEIGHT` requires both dimensions in 16–512 inclusive. It ignores the fourth byte. Output is a single JSON object with version 1, [thumbnail metrics](ANALYSIS.md), a 16-character hexadecimal `dhash` and arrays `at_zero_pct` and `at_max_pct` reporting RGB endpoint percentages in channel order. Measurement uses unrounded values. Apply `Metrics::for_review` in Rust before ranking.
- Validation failures exit nonzero, report on stderr and produce no stdout. Always check process status before keeping an output file. A shell redirect can truncate an existing file before the program runs.

## Standard-library Python binding

```python
from pixels import measure, render

frame = bytes([255, 0, 0, 123]) * 256
preset = b'{"version":1,"kind":"preset","params":{"saturation":-100}}'
edited = render(16, 16, frame, preset)
assert edited[:4] == bytes([127, 127, 127, 123])
assert measure(16, 16, edited)["brightness"] == 127
```

Each call starts one subprocess with a 60-second timeout. The binding prefers the installed worker. In a source checkout it uses the debug binary from the Cargo target directory by default. The Python wheel includes no worker. To run a release build, pass `binary="target/release/capture-pixels"` to either function or `--binary target/release/capture-pixels` to the Python command. For repeated high-throughput work, call the Rust library directly and keep buffers in the same process.

## Reference performance

`cargo run --release --offline --locked --example exposure` times 21 in-memory renders after warm-up on a synthetic 1536 × 1024 RGBA frame. The renderer builds one 256-entry lookup table for recipes limited to exposure, contrast and dehaze. Other edits use the general linear-light path. On an Apple M5 Max with Rust 1.89, +1 EV took a median 0.972 ms (p95 1.031 ms), compared with 23.534 ms (p95 23.978 ms) before the change. Twelve comparisons across six exposure settings with and without added contrast produced byte-identical frames. These numbers exclude process startup, loading, decoding and output encoding.

## Standalone runtime for a second machine

Build on the target OS and CPU architecture with Rust 1.89+ and Python 3.9+. Use a clean checkout. The runtime archive contains the optimized executable, Python modules, schemas and registered examples. It excludes the source tree, tests and Cargo build cache. It needs only Python and the host system libraries on a compatible Mac or Linux machine.

```sh
python3 -B package_runtime.py capture-core-runtime.tar.gz
mkdir runtime
tar -xzf capture-core-runtime.tar.gz -C runtime
(cd runtime/capture_core && shasum -a 256 -c SHA256SUMS)
python3 -I -B -S runtime/capture_core/distribution.py --self-test
(cd runtime && python3 -B -m capture_core.registry --evaluate detail-first mini-review)
```

Import `capture_core.pixels` from the directory containing the extracted package. The adapter automatically finds the bundled executable. The archive SHA-256 printed by the builder can be compared against a copy received through a trusted channel. The checksum list checks file integrity only. The default build is unsigned.

Omit the output argument to run the same release smoke test without saving the archive. The test checks the archive members, loads the extracted package with no user packages or tools on PATH, and exercises measurement, rendering, transforms, rules, XMP and model evaluation. The output command refuses to replace an existing file.

### Optional macOS worker signing

Use `python3 -B package_runtime.py --rehearsal` for an offline smoke test with an ad hoc signature. Add an output path to keep the private rehearsal archive. Only on an authorized signing Mac, use `python3 -B package_runtime.py --identity "$DEVELOPER_ID_SHA1" --team-id "$TEAM_ID" capture-core-worker-signed.tar.gz`. Supply the 40-digit hexadecimal fingerprint of a Developer ID Application certificate and the ten-character Apple team ID. This uses the signing key in the Mac keychain and contacts Apple's timestamp service.

The builder signs the freshly compiled worker with the hardened runtime and verifies the signature before calculating checksums. The timestamped build can change between runs. The archive and Python files still require trusted delivery. This command performs no notarization. The default private build uses neither the keychain nor the timestamp service.

### Check a standalone installation

Before executing an extracted runtime, compare its archive SHA-256 with a digest from a trusted channel. Run `python3 -I -B -S /path/to/capture_core/distribution.py --self-test` from any directory on the destination machine. This opt-in check launches the bundled worker. It needs no catalog, photos, network, Cargo or extra Python packages.

The command verifies the manifest first, then validates the local registry, previews the Silver Mono preset and checks the triage rule on two synthetic rows. The installed Python adapter measures a red 16 × 16 frame, renders it in monochrome, swaps red and blue through the supplied color table and checks alpha preservation. Expect exit status zero and `self_test.ok` true. `self_test.registry` counts validated entries. The result includes the usual manifest, shared Core and worker digests. In Python call `capture_core.distribution.self_test(root)` with the trusted standalone installation directory.

If a checksum fails, extract a clean copy into a fresh directory. If the worker fails, check the host OS and CPU architecture against the build and repeat on the intended machine. Omit `--self-test` for integrity checks alone. Use `--app` separately for a Capture Once installation.

## Try the original looks

Run these commands from the Core directory to list three original looks and write one self-contained recipe to a new destination. No photos or network connection are required.

```sh
python3 -I -B -S recipes.py originals
python3 -I -B -S recipes.py originals --name "Harbor lights" --output /path/to/Harbor.capture.json
```

| Name | Starting LUT strength | Treatment |
| --- | ---: | --- |
| Harbor lights | 50% | Cool shadows and copper highlights |
| Silver bleach | 65% | Muted color with a silver contrast curve |
| Amber daylight | 35% | Warm tones and faded shadows |

`originals.catalog()` returns the recipe ID, name, profile, look ID, adjustments and table dimension for each look. Listing leaves the 17³ tables unbuilt. `originals.table(row["look_id"])` generates and verifies the full table on first use and reuses it in memory. An unknown table ID returns `None`. Use the recipe's `params.lut_amount` for the mix. The exported recipe embeds the full table and retains the strength and other adjustments, so an offline recipient can preview it directly.

## Exchange look recipes

A Capture Once recipe (`.capture.json`) holds a name, profile, optional film look or LUT reference, and adjustments. It can include curves, grading and a color mixer. It excludes the photo, paths, capture metadata and framing. The name remains visible. Use a name you are comfortable sharing.

Run from the Core directory. These commands use standard Python and never contact the host or open a catalog.

```sh
python3 -I -B -S recipes.py inspect /path/to/received.capture.json
python3 -I -B -S recipes.py create /path/to/Coast.capture.json --name Coast --profile chrome --film classic_chrome --preset examples/soft-light.json
```

The result contains the validated `recipe`, its stable `id`, `lut_mode` and `needs_lut`. A reference-only recipe is valid without its table. If `needs_lut` is true, supply the exact table to check the match. A mismatch fails. The CLI prints no embedded samples and never searches other folders.

```sh
python3 -I -B -S recipes.py create Reference.capture.json --name Coast --lut Color.cube --lut-amount 0.5
python3 -I -B -S recipes.py inspect Reference.capture.json --lut Color.cube
python3 -I -B -S recipes.py attach Reference.capture.json Full.capture.json --lut Color.cube
python3 -I -B -S recipes.py extract Full.capture.json Restored.cube
python3 -I -B -S recipes.py detach Full.capture.json Reference-only.capture.json
```

Choose new output paths on a local filesystem. Existing destinations are never replaced. `create --lut Color.cube` records a reference by default. Add `--embed` to include the table. Only embed or redistribute tables you have permission to share. Extracting a table preserves the exact compiled float32 samples and domain. It excludes titles, comments, recipe sliders and other adjustments. `detach` leaves the table reference intact. A recipient still needs the same LUT. The recipe ID covers the validated name, profile, look and settings. The file checksum also covers the representation, including any embedded data. Neither identifies the sender.

`params.lut_amount` sets the strength of a `cube:` look independently of `profile_amount`. Use a number from 0 (bypass) to 1 (full strength, the default). A 50% mix is `0.5`. The amount lives in the recipe and requires a valid table reference even at zero. It is unavailable in numeric presets. Inspect, attach and detach preserve it. Extract writes the full table alone. Keep the recipe to reproduce the mix.

### Python API

```python
from pathlib import Path
from capture_core import look, recipes

with Path("Full.capture.json").open("rb") as source:
    data = source.read(look.MAX_SOURCE + 1)
report = recipes.inspect(data)
settings, table = look.parse(data)
assert look.identity(settings) == report["id"]
reference = look.encode(settings)
if table is not None:
    recovered_bytes = recipes.cube_bytes(table)
```

`look.parse` accepts unique-key UTF-8 version 1 recipe JSON up to 6 MiB. `look.encode(settings, table)` embeds a checked table that matches the look ID. `recipes.inspect(data, lut=...)` also accepts the separate .cube as bytes. A validated numeric preset may be used with `create --preset` if it omits rotation. The Rust worker's `pixels.apply_cube` applies the table alone. Use the Capture Once renderer to preview the entire edit.

To resolve a reference with a separately supplied table, use `recipes.attach(source, lut)`. Both inputs and the returned recipe are bytes. No file or library is changed.

```python
from pathlib import Path
from capture_core import cube, look, recipes

with Path("Reference.capture.json").open("rb") as source:
    reference = source.read(look.MAX_SOURCE + 1)
with Path("Color.cube").open("rb") as source:
    lut = source.read(cube.MAX_BYTES + 1)
resolved = recipes.attach(reference, lut)
assert recipes.inspect(resolved)["id"] == recipes.inspect(reference)["id"]
```

The SDK requires a reference-only recipe and UTF-8 `.cube` text up to 16 MiB. It compares the SHA-256 of the compiled table, including its domain and samples, with the recipe's look ID. Changes to comments or titles are fine. Invalid input, a mismatched table or an already embedded recipe raises `ValueError`. A successful match preserves all adjustments, including zero strength. Preview the result before adding it to a library.

## Verify a portable book

A photographer can give you the Portable Copy folder or the stored ZIP, plus the SHA-256 of `manifest.sha256` shown in Capture Once. Run the following in the package directory. Replace the variables with the path and sender’s digest.

```sh
python3 -B portable.py "$BOOK_PATH" --manifest-sha256 "$EXPECTED_DIGEST"
```

The standard-library verifier reads every listed file locally in chunks. It checks the version 1 book document, asset references, expected filenames and SHA-256 values. It rejects local file paths in any field name or text, including home folders, `file:` URLs, mounted volumes and Windows paths. Web URLs are allowed. A matching digest links the copy to the expected manifest. Without an independently obtained digest the check only establishes internal consistency. If the result is a draft, request a final copy before going to print. Exit status 1 indicates failure. The JSON report lists missing, changed or unexpected files. Check page layout and color separately.

Use `capture_core.portable.verify_portable_copy(path, expected_manifest_sha256=expected, expected_book_id=book_id)` for integrations. It accepts a folder, a ZIP path or an open seekable binary ZIP stream and leaves the cursor in place. No extraction, renderer, database, Rust install, external services or original photos are needed. The archive uses uncompressed ZIP members including ZIP64 for large files. Keep the original archive intact. Extra files added by a file manager can cause the extracted folder to fail verification.

### Resume a requested transfer

On macOS or Linux, import the receiver from the unpacked package's parent. Supply a trusted SHA-256 of the expected **manifest**, an optional book ID, and a host callback. The callback owns the connection, timeouts and authorization. The SDK does not open connections.

```python
from capture_core.receive import receive_portable

def fetch(offset, etag):
    headers = {'Accept-Encoding': 'identity'}
    if offset:
        headers.update({'Range': f'bytes={offset}-', 'If-Range': etag})
    return open_response(headers)  # Your host returns a response context manager.

report = receive_portable(destination, manifest_sha256, fetch, expected_book_id=book_id)
print(report['bytes'], report['resumed_from'], report['draft'])
```

The response needs `status`, `headers` and `read(n)`, as in Python's HTTPResponse. Both 200 and 206 require Content-Length, X-Manifest-SHA256 and a strong ETag containing the quoted lowercase SHA-256 of the actual ZIP. A 206 must cover the entire remaining range with the original ETag and matching Content-Range. A 200 starts a complete transfer even when a range was requested. The SDK requests at most 1 MiB per response read. Before publication, it checks the saved ZIP hash, manifest, book and all referenced assets. It reads stored members in file order so both the archive and member hashes can use the same on-disk bytes. It also checks ZIP64 records, headers and comments against the archive hash.

Use a new filename in a trusted, writable local directory with space for the ZIP. The receiver needs file locking. It never replaces an existing output. On exFAT and other filesystems without hard links, it reserves the new name with an empty file and then moves the finished ZIP over it. If the process is killed between those steps, an empty file remains. Delete it and retry the same destination to finish offline. Do not let another program write to that name during a transfer. After a transport error or EOFError, retry with the same destination and digest. A private sibling directory named `.<filename>.capture-part` retains the partial copy, including a complete copy awaiting publication. The SDK can finish a complete transfer offline. If a disk sync or local read fails, correct the storage issue and retry the same destination. The complete partial stays in place and the receiver retries the sync before verification. A checksum or book validation failure raises ValueError and discards the failed payload. If only `expected_book_id` differs, the verified download is kept so a corrected ID can finish offline. Fix mismatched receipt or response details before retrying. OSError indicates a filesystem, locking or transport problem.

## Preview a batch crop

Supply a numeric preset, photo IDs and the requested layout separately. Run `python3 -B sdk.py examples/soft-light.json --entries 3 2 --aspect-ratio 4:5` to print a dry run for a compatible batch host. This command works offline. Add `--border even 3 '#F0efE1'` to request a three percent border. Quote the hex color in a shell. Follow the [offline zine example](RULES.md#preview-an-edit-for-a-reviewed-zine) to reuse a reviewed selection.

To add a border from Python, run the following from the unpacked package's parent directory.

```python
from pathlib import Path
from capture_core import sdk

data = Path('capture_core/examples/soft-light.json').read_bytes()
request = sdk.preview_request(data, [3, 2], aspect_ratio='4:5',
                              border=dict(style='even', width_pct=3, color='#F0efE1'))
crop = sdk.centered_crop_for_aspect(3 / 2, '4:5')
```

For a saved standalone draft, call `sdk.plan_preview_request(data, rows, draft, group=2, aspect_ratio='4:5', border=dict(style='even', width_pct=3))`. Pass freshly scoped metadata rows and the decoded draft. The function revalidates every selection before taking one group in the reviewed order. Group numbers start at one. Omit `group` to select all groups. Only IDs, preset edits and requested layout go into the dry run. A draft with host references requires review in Capture Once.

Batch requests accept the names in `sdk.ASPECT_PRESETS`. Any crop except `original` requests cached geometry. If the host lacks dimensions, report that limitation before trying a different workflow. For the batch border, choose `even`, `polaroid` or `gallery_mat`, a width from 0 to 20 percent and an RGB hex color. Use `sdk.script_border(value)` to validate the batch border, lowercase the color and fill missing fields with `even`, 0 and `#ffffff`. The preset itself can only contain numeric controls.

For local calculations, `centered_crop_for_aspect` takes the oriented width divided by height and either a preset name or a positive numeric target ratio. Its result contains normalized `x`, `y`, `w` and `h` values. The rectangle retains the largest centered area with the requested ratio. This calculation does not inspect an image or infer the subject.

## Plan a print border

The Python SDK can calculate the canvas before rendering. Pass the cropped, oriented image dimensions as positive integer pixels. `sdk.validate_border` returns a copy of the three required fields, preserving the style name and hex color case. Borders are separate from v1 numeric presets.

```python
from capture_core import sdk

border = sdk.validate_border(dict(style='polaroid', width_pct=10, color='#F0efE1'))
layout = sdk.frame_layout(480, 640, border)
assert layout == dict(width=576, height=832, left=48, right=48, top=48, bottom=144)
```

The unit is 0–25% of the shorter edge. Use `#RRGGBB` colors. An omitted border, a zero percentage or `none` leaves the image unchanged. `even` adds one unit on every edge. `polaroid` and `weighted` use three units at the bottom. `museum` and `gallery_mat` use 1.5 units on the sides and top and two units on the bottom. Each margin rounds independently to the nearest pixel, with ties rounded up. Both input and output must fit within 24,000 pixels per edge and 100 megapixels. Invalid settings or dimensions raise `ValueError`.

## Write a 16-bit RGB print master

The Python SDK accepts top-to-bottom, packed, big-endian **RGB16** chunks without alpha. Use `rgb16.write_tiff(stream, width, height, icc, metadata, chunks)` with a new binary stream positioned at zero. Pass the RGB ICC profile that describes the actual pixels. The caller owns decoding, color conversion, orientation and edits. The SDK checks the profile header and byte count, then writes a single uncompressed strip with 300 dpi tags, an embedded profile and an ASCII JSON image description. Only put portable edit settings in metadata.

Stage output privately. The writer requires an exact integer byte count for each write and calls `flush()` once before returning if the stream supports it. Close the stream yourself and publish only after both writing and closing succeed. Discard the staging file on any error, including short or excess input, short writes, interruptions and delayed device failures. Use `os.fsync()` before closing when durable file storage is required. The return value is the byte offset of the pixel data. Each dimension is limited to 24,000 pixels and the frame to 100 megapixels. The existing RGBA8 CPU renderer remains an independent API.

## Display-referred 3D LUTs

```sh
python3 -B cube.py examples/swap-rb.cube
python3 -B pixels.py cube 640 480 --cube examples/swap-rb.cube --amount 0.5 < frame.rgba > corrected.rgba
```

Use `pixels.apply_cube(width, height, frame, cube_bytes, amount=0.5)` for one straight-alpha sRGB RGBA8 frame. To reproduce the LUT portion of a recipe, pass `amount=settings["params"].get("lut_amount", 1.0)`. For repeated rendering, compile once with `cube.parse(cube_bytes).blob` and pass the resulting bytes to Rust `capture_core::cube::Cube::decode`. Reuse the decoded table with `render_rgba_with_amount(&mut pixels, 0.5)` or `render_rgba(&mut pixels)` at full strength. The raw worker accepts `capture-pixels cube WIDTH HEIGHT TABLE_BYTES [--amount FRACTION]` with the compiled table followed by the frame on stdin.

The renderer clamps lookup coordinates to the declared domain and interpolates the table in three dimensions. It blends in encoded sRGB using `input + (mapped - input) * amount` before clipping to display range and rounding to bytes. Alpha stays unchanged. The example table exchanges red and blue at full strength. A red pixel at half strength becomes (128, 0, 128).

The importer accepts UTF-8 files up to 16 MiB, at most 4096 characters per line, one LUT_3D_SIZE from 2 to 65, and exactly N³ red-fastest RGB triplets. DOMAIN_MIN and DOMAIN_MAX default to zero and one. LUT_3D_INPUT_RANGE can replace both. Numbers must be finite within ±16 with each domain span at least 0.00001. 1D shapers, combined transforms and unrecognized directives fail. A camera-log or HDR transform needs its own input encoding conversion before this step.

The CCL1 binary layout consists of ASCII CCL1, a little-endian u32 dimension, six little-endian float32 domain bounds (RGB minima then RGB maxima) and N³ RGBA float32 rows with alpha 1. A look identifier contains the lowercase unpadded base32 SHA-256 of that blob after the `cube:` prefix. Comments, titles and filenames do not affect identity.

### Compare an installed SDK with Capture Once

Use a fresh directory for each installation. Keep scripts, generated photos and other outputs outside that directory. Run these commands from the parent of the extracted directories.

```sh
python3 -B capture_core/distribution.py
python3 -B capture_core/distribution.py --app CaptureOnce
```

The checker verifies every listed file and the worker's executable bit. It rejects missing files, links and unexpected additions, except for Finder metadata and Python bytecode caches that match the listed source. It rejects altered caches and those from another Python version. Delete `__pycache__` if that happens, and run Python with `-B` to avoid creating it. Compare `core_sha256` to check that both packages ship the same shared Python modules, schemas, registry and sample data. Separate `worker_sha256` and `manifest_sha256` values identify each implementation and complete file list. Equal Core digests do not imply identical pixel output between Swift and Rust. Use a trusted archive digest before running either program. The included checksums detect accidental drift and provide no publisher authentication.
