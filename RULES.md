# Rules SDK

## First run with an installed Capture Core package

For a [native check without Python](PIXELS.md#first-check-on-a-mac), use `./bin/capture-pixels --self-test` in a trusted standalone runtime. For the rules SDK, use Python 3.9 or later. In the extracted `capture_core` directory, run the following offline check. It checks the installed files and exercises the bundled native worker with synthetic pixels.

```sh
python3 -I -B -S distribution.py --self-test
```

Look for `"ok": true` under `self_test`. If you are in a source checkout, skip that command. Use `sh check.sh` there for the full suite with Rust installed.

### Compare triage and publication order

These two commands use only the five supplied metadata rows. They require no photo files, model, renderer or network. Both print JSON and leave the inputs unchanged.

```sh
python3 -B rules.py examples/rules/triage.json --rows examples/rules/frames.json
python3 -B editorial.py --rows examples/rules/frames.json --collection Demo --format carousel --min-rating 3
```

The triage preview returns frames **3, 1, 5, 4** in that order. Frame 2 is filtered out. Frame 3 meets both rules and takes the first label, Print shortlist. Frame 1 already has a recipe, frame 4 is rejected and frame 5 already has its suggested tag. Only frame 5 gets an edit suggestion.

The carousel draft selects **3, 1, 5**. It excludes rejected photos and those below three stars. Use `--order chronological` to sort by logged calendar day, then ID. Missing or impossible dates go last. Supply a UTF-8 JSON array with unique field names and a distinct positive integer `id` below 2⁵³ per row. The collection name labels the input. Filter the rows to one collection before planning.

### Use the Python SDK

Run this example in the same directory. It uses the triage fixture and builds a short zine from two synthetic rows. The subject tag identifies a landscape. A wide crop alone cannot establish the subject.

```sh
python3 -B -S - <<'PY'
from pathlib import Path
import editorial, rules

pack = Path('examples/rules/triage.json').read_bytes()
frames = Path('examples/rules/frames.json').read_bytes()
print([hit['id'] for hit in rules.preview(pack, frames)['hits']])

coast = [dict(id=7, tags=['landscape'], color_mode='bw'),
         dict(id=8, tags=['landscape'], color_mode='color')]
brief = 'turn @"Coast" into zines. focus on black and white landscapes'
draft = editorial.plan(coast, **editorial.parse_brief(brief))
print([item['id'] for item in draft['groups'][0]['items']])
PY
```

Expected output is `[3, 1, 5, 4]` followed by `[7]`. From the package's parent directory, import with `from capture_core import editorial, rules`. See the [agent skill](.agents/skills/capture-core/SKILL.md) for draft review and scheduling.

## Preview an edit for a reviewed zine

From the extracted `capture_core` directory, create a private working folder for this example. All eleven rows are synthetic. Nine match the brief, one is in color and one was rejected. No image files, models or network services are used.

```sh
work=$(mktemp -d)
python3 -B -S - "$work/Coast.json" <<'PYTHON'
import json, sys
from pathlib import Path

rows = [dict(id=i, rating=3, tags=['landscape'], color_mode='bw') for i in range(1, 10)]
rows.append(dict(id=10, tags=['landscape'], color_mode='color'))
rows.append(dict(id=11, tags=['landscape'], color_mode='bw', flag='reject'))
Path(sys.argv[1]).write_text(json.dumps(rows), encoding='utf-8')
PYTHON
python3 -B -S editorial.py --rows "$work/Coast.json" \
  'turn @"Coast" into zines. focus on black and white landscapes' > "$work/Review.json"
cat "$work/Review.json"
```

Review the groups before preparing an edit. The first issue holds IDs 1 through 8. The second has only photo 9. Request the Silver Mono preset, centered 4:5 crop and a white gallery mat for that second issue. Print the schedule for the entire selection separately.

```sh
python3 -B -S sdk.py examples/silver-mono.json --plan "$work/Review.json" \
  --rows "$work/Coast.json" --group 2 --aspect-ratio 4:5 --border gallery_mat 3 '#ffffff'
python3 -B -S editorial.py --rows "$work/Coast.json" --resume "$work/Review.json" --schedule-csv
```

The request should contain `"dry_run": true`, only ID 9 and `"geometry": "cached"`. The schedule has a header and nine rows. Nothing is uploaded, rendered or saved to a photo library. Assess the crop and border in a compatible host before deciding on an edit.

For your own standalone drafts, supply fresh metadata scoped to the original collection. The whole draft must still qualify, even if you request just one group. If a selected photo is missing, rejected or no longer eligible, recheck the selection. New matches stay out of a reviewed sequence. Omit `--group` to preview all selected photos, up to 500. The CLI rejects empty selections. Use `--entries` separately for a direct selection.

A standalone plan can check IDs and logged facts only. Only the originating app can check its catalog's photo references. Resume a Capture Once plan containing `collection_id` in Capture Once. The SDK refuses to drop those references when building a batch.

## Write a rule

```json
{
  "version": 1,
  "kind": "rules",
  "order": "-rating",
  "rules": [
    {
      "label": "Review highlights",
      "when": [["highlight_clip", "gte", 5], ["flag", "eq", "none"]],
      "tags": ["review:highlights"],
      "edit": {"highlights": -15}
    }
  ]
}
```

Use the [rules schema](rules-v1.schema.json) for fields and the [preset schema](preset-v1.schema.json) for edit ranges. The example above needs precomputed `highlight_clip` and `flag` values. Missing and NaN values fail their condition. The SDK only compares supplied fields, including any precomputed quality or personal score. It never computes these measurements.

- Supply 1–32 rules with distinct, trimmed labels and 1–12 conditions per rule. All conditions in a rule must match. The first matching rule wins. Unmatched frames produce no suggestion.
- Compare numbers using `eq`, `gte` or `lte`. Text supports exact, case-sensitive `eq` only. Prefix the order field with `-` for descending order. Missing sort keys always come last. Ties use ascending frame ID.
- Labels group the preview. Only explicit tags produce tag proposals. Keep each label and tag to 1–64 printable characters and the total at most 32 tags per frame. Existing tags are preserved. A frame that would exceed the limit gets no tag proposal and has `tags_blocked` set to true. Other frames are unaffected. Rejected frames and existing recipes block edit suggestions.
- Use UTF-8 with unique keys. Rule files are limited to 64 KiB. The fixture CLI accepts 1–500 records in a JSON array up to 4 MiB. Each frame has a unique positive signed 64-bit integer `id`. Other allowed fields are the schema's comparison fields, `tags` and a boolean `has_recipe`. Use synthetic metadata only.

## Preview in a compatible host

```sh
python3 -B rules.py examples/rules/triage.json --entries 1 2 3
```

This prints a `rule_plan` dry-run request. The host selects the entries, authorizes the operation and supplies metadata. The SDK never sends the request. The response contains ordered hits, comparison evidence, unmatched count and separate dry-run proposals grouped by identical tags or edits. The document cannot specify a script, selection, output path or write action.

For Python callers, `rules.preview(pack_bytes, frames_bytes)` evaluates a fixture. `rules.preview_request(pack_bytes, entry_ids)` builds the host request. `rules.plan(spec, rows)` is the lower-level interface for trusted, typed metadata and the normalized output of `rules.parse_rules(pack_bytes)`.

## Benchmark triage

From a source checkout, run `python3 -B benchmarks/triage.py`. It builds 41,016 synthetic metadata rows and reports the median duration of 14 calls to `rules.plan` with the example triage rules. Input preparation, JSON encoding and hashing are outside the timed section. The script checks that every run produces identical compact JSON.

Expect 27,733 hits, 81 proposed scripts and SHA-256 `7b63c5ce5e525e0d0388fc1d2982a8a78e0bcd1d4e60214940b035899f4d2d10`. Compare timings on the same machine and Python version after checking the digest.
