#!/bin/sh
set -eu
cd "$(dirname "$0")"
cargo fmt --all -- --check
cargo clippy --offline --locked --all-targets -- -D warnings
cargo fmt --manifest-path apple/bridge/Cargo.toml -- --check
cargo clippy --manifest-path apple/bridge/Cargo.toml --target-dir "${CARGO_TARGET_DIR:-target}/bridge" --offline --locked --all-targets -- -D warnings
cargo test --offline --locked
cargo test --release --offline --locked
cargo build --offline --locked --bin capture-pixels
python3 -B schema.py --check
python3 -B -m unittest discover -s tests -v
python3 -B sdk.py examples/soft-light.json >/dev/null
python3 -B registry.py >/dev/null
python3 -B rules.py examples/rules/triage.json --rows examples/rules/frames.json >/dev/null
python3 -B transform.py examples/transforms/gentle.json examples/soft-light.json >/dev/null
python3 -B registry.py --evaluate detail-first mini-review >/dev/null
python3 -B package_runtime.py
