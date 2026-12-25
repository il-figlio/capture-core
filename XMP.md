# XMP sidecars

Use `xmp.encode` to create a new UTF-8 sidecar and `xmp.decode` to inspect one. Neither function writes files. The original image and original sidecar stay with the caller.

```python
import xmp

data = xmp.encode(rating=4, label="Green", tags=["wildlife", "print"],
                  params={"exposure": 0.5, "contrast": 12})
assert xmp.decode(data)["params"]["exposure"] == 0.5
```

The supported subset includes integer [XMP ratings and labels](https://developer.adobe.com/xmp/docs/xmp-namespaces/xmp/), a [Dublin Core](https://developer.adobe.com/xmp/docs/xmp-namespaces/dc/) keyword bag and eleven [Camera Raw](https://developer.adobe.com/xmp/docs/xmp-namespaces/crs/) numeric fields. Ratings run from -1 for rejection to 5. Keywords are limited to 32 entries with 64 printable characters each. An omitted property carries no instruction to clear metadata.

| Stored controls | Camera Raw properties |
| --- | --- |
| exposure, contrast, highlights, shadows, whites, blacks, clarity | Exposure2012, Contrast2012, Highlights2012, Shadows2012, Whites2012, Blacks2012, Clarity2012 |
| saturation, vibrance, dehaze, texture | Saturation, Vibrance, Dehaze, Texture |

## Read sidecars from other editors

By default one invalid field rejects the whole document. Use `lenient=True` to keep the valid fields when another editor exceeds these limits.

```python
result = xmp.decode(data, lenient=True)
for item in result["skipped"]:
    print(item["property"], item["reason"])
```

`skipped` is always present in this mode and has one row per omitted value. Only the first 32 valid keywords are kept. Malformed XML, custom entities and named subjects still raise `ValueError`. Do not write a partial result back as a replacement, because the skipped values would be lost.

## Limits

Accepts an unnamed RDF subject, attributes or simple elements, and up to 256 KiB. Unknown read properties are ignored. Duplicate mapped properties, custom entities and values outside the control bounds fail validation unless reading is lenient. Always save a new file. This is a subset converter and cannot preserve unknown metadata. Tone curves, color profiles, proprietary masks and white balance are outside this contract. Identical slider values may look different between engines.
