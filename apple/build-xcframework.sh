#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
root=$PWD
build="$root/target/apple"
output="$root/apple/CaptureCoreFFI.xcframework"
export MACOSX_DEPLOYMENT_TARGET=11.0 IPHONEOS_DEPLOYMENT_TARGET=13.0
export RUSTFLAGS="--remap-path-prefix=$root=."
args=()
for target in aarch64-apple-darwin x86_64-apple-darwin aarch64-apple-ios aarch64-apple-ios-sim; do
    cargo build --release --locked --offline --manifest-path apple/bridge/Cargo.toml --target-dir "$build" --target "$target"
done
lib=libcapture_core_ffi.a
xcrun lipo -create "$build"/{aarch64,x86_64}-apple-darwin/release/"$lib" -output "$build/$lib"
for path in "$build/$lib" "$build"/aarch64-apple-ios{,-sim}/release/"$lib"; do
    args+=(-library "$path" -headers "$root/apple/include")
done
rm -rf "$build/CaptureCoreFFI.xcframework"
xcodebuild -create-xcframework "${args[@]}" -output "$build/CaptureCoreFFI.xcframework"
# Any archive of the framework then carries the license.
cp LICENSE "$build/CaptureCoreFFI.xcframework/LICENSE"
rm -rf "$output"
mv "$build/CaptureCoreFFI.xcframework" "$output"
