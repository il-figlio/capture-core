// swift-tools-version: 5.9
import PackageDescription
import Foundation

// Source builds can use the locally built framework; consumers get the pinned release.
let local = "apple/CaptureCoreFFI.xcframework"
let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
let ffi: Target = FileManager.default.fileExists(atPath: root.appendingPathComponent(local).path)
    ? .binaryTarget(name: "CaptureCoreFFI", path: local)
    : .binaryTarget(name: "CaptureCoreFFI",
                    url: "https://github.com/il-figlio/capture-core/releases/download/v0.1.2/CaptureCoreFFI.xcframework.zip",
                    checksum: "83abe4ee1ef8026871b8c901cdc54d09342f93b320f53dd779ce031fc1a88381")

let package = Package(
    name: "CaptureCore",
    platforms: [.macOS(.v11), .iOS(.v13)],
    products: [.library(name: "CaptureCore", targets: ["CaptureCore"])],
    targets: [
        ffi,
        .target(name: "CaptureCore", dependencies: ["CaptureCoreFFI"], path: "apple/Sources"),
        .testTarget(name: "CaptureCoreTests", dependencies: ["CaptureCore"], path: "apple/Tests")
    ]
)
