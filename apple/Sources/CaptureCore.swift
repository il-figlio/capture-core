import CaptureCoreFFI

public enum CaptureCore {
    public enum RenderError: Error, Equatable {
        case malformedBuffer, invalidPreset, backendFailure
    }

    public static func renderRGBA(
        _ pixels: inout [UInt8], exposure: Double, contrast: Double, saturation: Double
    ) throws {
        let status = pixels.withUnsafeMutableBufferPointer { buffer in
            capture_core_render_rgba(buffer.baseAddress, buffer.count, exposure, contrast, saturation)
        }
        switch status {
        case 0: return
        case 1: throw RenderError.malformedBuffer
        case 2: throw RenderError.invalidPreset
        default: throw RenderError.backendFailure
        }
    }
}
