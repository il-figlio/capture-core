use capture_core::{
    render::{Cpu, RenderBackend},
    Preset,
};

/// # Safety
/// A non-null pixels pointer must exclusively reference len writable, initialized
/// bytes in one allocation for the duration of this call.
#[no_mangle]
pub unsafe extern "C" fn capture_core_render_rgba(
    pixels: *mut u8,
    len: usize,
    exposure: f64,
    contrast: f64,
    saturation: f64,
) -> i32 {
    if pixels.is_null() || len > isize::MAX as usize || len == 0 || !len.is_multiple_of(4) {
        return 1;
    }
    let Ok(preset) = Preset::new([
        ("exposure", exposure),
        ("contrast", contrast),
        ("saturation", saturation),
    ]) else {
        return 2;
    };
    // SAFETY: caller guarantees exclusivity and extent; pointer and size checked above.
    let bytes = unsafe { std::slice::from_raw_parts_mut(pixels, len) };
    match Cpu.render_rgba(bytes, &preset) {
        Ok(()) => 0,
        Err(_) => 3,
    }
}
