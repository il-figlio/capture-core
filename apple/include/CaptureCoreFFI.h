#pragma once
#include <stddef.h>
#include <stdint.h>

// Borrows exclusive access to len initialized bytes. Returns 0 on success,
// 1 for malformed RGBA, 2 for invalid controls, 3 for backend failure.
int32_t capture_core_render_rgba(uint8_t *pixels, size_t len, double exposure,
                                 double contrast, double saturation);
