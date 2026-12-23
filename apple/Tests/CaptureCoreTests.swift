import CaptureCore
import XCTest

final class CaptureCoreTests: XCTestCase {
    func testExposurePreservesAlpha() throws {
        var pixels: [UInt8] = [128, 0, 255, 37, 0, 128, 0, 0]
        try CaptureCore.renderRGBA(&pixels, exposure: 1, contrast: 0, saturation: 0)
        XCTAssertEqual(pixels, [176, 0, 255, 37, 0, 176, 0, 0])
    }

    func testSaturationAndContrast() throws {
        var pixels: [UInt8] = [255, 0, 0, 255]
        try CaptureCore.renderRGBA(&pixels, exposure: 0, contrast: 0, saturation: -100)
        XCTAssertEqual(pixels, [127, 127, 127, 255])
        try CaptureCore.renderRGBA(&pixels, exposure: 0, contrast: 100, saturation: 0)
        XCTAssertEqual(pixels, [44, 44, 44, 255])
    }

    func testMalformedBuffer() {
        for original: [UInt8] in [[], [1, 2, 3, 4, 5]] {
            var pixels = original
            XCTAssertThrowsError(try CaptureCore.renderRGBA(&pixels, exposure: 1, contrast: 0, saturation: 0)) {
                XCTAssertEqual($0 as? CaptureCore.RenderError, .malformedBuffer)
            }
            XCTAssertEqual(pixels, original)
        }
    }

    func testInvalidControlsLeavePixelsUnchanged() {
        var pixels: [UInt8] = [128, 2, 3, 4]
        for value in [101.0, .nan, .infinity] {
            XCTAssertThrowsError(try CaptureCore.renderRGBA(&pixels, exposure: 1, contrast: value, saturation: 0)) {
                XCTAssertEqual($0 as? CaptureCore.RenderError, .invalidPreset)
            }
            XCTAssertEqual(pixels, [128, 2, 3, 4])
        }
    }
}
