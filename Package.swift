// swift-tools-version: 5.9
import PackageDescription
import Foundation

// Source builds can use the locally built framework; consumers get the pinned release.
let local = "apple/CaptureCoreFFI.xcframework"
let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
let ffi: Target = FileManager.default.fileExists(atPath: root.appendingPathComponent(local).path)
    ? .binaryTarget(name: "CaptureCoreFFI", path: local)
    : .binaryTarget(name: "CaptureCoreFFI",
                    url: "https://github.com/il-figlio/capture-core/releases/download/v0.1.1/CaptureCoreFFI.xcframework.zip",
                    checksum: "c1a38f941a7625312be73ba33793114bff9bc24e09ec9a523121ceed26dd0aa3")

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
