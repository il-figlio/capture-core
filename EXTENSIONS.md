# Local extensions

The registry ships with each reviewed checkout and installed runtime. It works without a network connection. From the directory containing `registry.py`, list entries and copy the reviewed preset to your own folder.

```sh
python3 -B registry.py
python3 -B registry.py --install silver-mono
```

The command prints the copied file's path. Use that path with `python3 -B sdk.py "PATH"`. The same behavior is available through `registry.install("silver-mono")`.

- Packaged Core, a pip install and the Core embedded in Capture Once use `~/Library/Application Support/Capture Core/Extensions` on macOS. Linux uses `$XDG_DATA_HOME/capture-core/extensions`, falling back to `~/.local/share/capture-core/extensions` when the variable is unset or relative.
- Source checkouts use the current directory by default. To choose a different existing directory, add `--directory "/path/to/folder"`. Keep your copies and edits outside installed packages. The entire Mac application bundle is protected, including folders outside the runtime directories. Use a source checkout for registration.

Installation checks the SHA-256 from [the index](registry.json) and refuses to overwrite an existing file. The catalog includes presets, rules, transforms, numerical models and synthetic datasets. The digest detects changes relative to that index. Trust the source of the checkout separately. There is no remote marketplace or automatic update service.

## Make a new preset from an existing one

```sh
python3 -B transform.py examples/transforms/gentle.json examples/soft-light.json
```

Redirect stdout to a new JSON file outside the installation to keep the result. A compatible editor can import it like any v1 preset. The example scales four adjustments to half strength. Exposure falls from 0.25 to 0.125 stops.

```json
{
  "version": 1,
  "kind": "transform",
  "steps": [
    ["scale", "exposure", 0.5],
    ["add", "shadows", 5],
    ["set", "grain", 12]
  ]
}
```

Steps run in order. Only `set` introduces a missing control. Each intermediate result must be within the [control bounds](preset-v1.schema.json). A bad step rejects the whole result. Program and input are at most 16 KiB each. A program accepts 1–32 steps with finite numeric operands from -50000 to 50000.

The parent validates both inputs and sends normalized numeric data and operations to a fresh Python worker with a three-second timeout. It checks the returned preset again. The interpreter implements three operations and offers no paths, network requests, loops, imports or code execution. The worker is ordinary Python with isolated interpreter flags. It has no operating-system sandbox and must never load third-party code. Executable plugins require a separate design and review.

## Submit a registry entry

Work on a branch in a local checkout. Registration changes only the local index. It does not publish anything or activate a model.

1. Place an original v1 JSON file under `examples/` for presets or the corresponding `examples/rules/`, `examples/transforms/`, `examples/models/` or `examples/datasets/` folder. The filename stem becomes a unique ID of 1–48 lowercase letters, digits and hyphens, starting with a letter or digit.
2. Use `--register` to validate the file, verify existing entries and add a SHA-256 digest and version. Avoid concurrent registration in one checkout. Review changes to the JSON and index together.
3. Run `sh check.sh` and include the expected behavior in your pull request. Existing IDs are protected against replacement. Use a new ID for an alternative.

For example, copy the sample under a fresh name and edit the weights before registration.

```sh
cp examples/models/detail-first.json examples/models/my-model.json
python3 registry.py --register examples/models/my-model.json --name 'My model'
python3 registry.py --evaluate my-model mini-review
git diff -- registry.json
```

## Compare a model on synthetic pairs

```sh
python3 registry.py --evaluate detail-first mini-review
```

The [model](examples/models/detail-first.json) supplies four finite weights between 0 and 100, at least one positive. The score is rounded to three decimals before comparing the two frames.

```text
detail × ln(1 + sharpness)
− shadow × shadow_clip
− highlight × highlight_clip
− exposure × abs(brightness − 128)
```

The baseline uses 10, 0.6, 0.6 and 1/12 respectively. No model code or model binary is loaded. Evaluation only prints the entry digests, choices, tie counts, correct counts and `applied: false`. Ties earn no credit.

A [dataset](examples/datasets/mini-review.json) holds 1–500 synthetic pairs with a left frame, a right frame and a `pick` of `left` or `right`. Each frame supplies only sharpness (0–1,040,400), luminance clipping percentages (0–100 each, sum at most 100) and mean brightness (0–255). Both dataset and model files are limited to 512 KiB. Do not include personal votes, identifiers, file paths or photos.

The two scorers each match three of four sample preferences and disagree on two choices. These four constructed cases test the evaluation workflow. They cannot establish which model works best for a real photographer.
