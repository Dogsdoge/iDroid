#!/usr/bin/env python3
"""A device without the fragment-shader interlock still gets the function, its raster order
groups left unordered: metal2vulkan's lowering refuses such a function today, and the window
server's iOS 16 inplace_copy_lph is one (the copy reads and writes the same attachment). The
ordering it loses is between fragments of one draw; the pass still runs.

  gpu/host/rog-relax.py METAL2VULKAN_SRC
"""
import sys

root = sys.argv[1]
rog = root + "/crates/metal2vulkan/src/lower/fragment/rog.rs"
mod = root + "/crates/metal2vulkan/src/lower/fragment/mod.rs"

s = open(rog).read()
a = "pub(super) fn mode(cx: &SelectCx<'_>) -> Result<ExecMode, Error> {"
b = """    if cx.profile.fields().fragment.pixel_interlock {
        return Ok(ExecMode::PixelInterlockOrdered);
    }
    Err(Unsupported::needs_any_of(
        Feature::RasterOrderGroups,
        vec![vec![Capability::Feature(
            VkFeature::FragmentShaderPixelInterlock,
        )]],
    )
    .into())
}"""
if a not in s or b not in s:
    raise SystemExit("rog-relax: mode() is not where it was")
s = s.replace(a, "pub(super) fn mode(cx: &SelectCx<'_>) -> Result<Option<ExecMode>, Error> {")
s = s.replace(b, """    if cx.profile.fields().fragment.pixel_interlock {
        return Ok(Some(ExecMode::PixelInterlockOrdered));
    }
    // No interlock: the function is built without one, unordered between the fragments that
    // cover one pixel (a degrade, not Metal's answer).
    Ok(None)
}""")
s = s.replace("""        // Metal orders raster order groups between fragments only.
        return Err(Unsupported::not_implemented(Feature::RasterOrderGroups).into());""",
"""        // Metal orders raster order groups between fragments only.
        return Err(Unsupported::not_implemented(Feature::RasterOrderGroups).into());""")
# The relaxed path no longer names two of the imports the refusal used.
s = s.replace("use std::collections::BTreeSet;", "#![allow(unused_imports)]\n\nuse std::collections::BTreeSet;", 1)
open(rog, "w").write(s)

m = open(mod).read()
c = """    let interlock = if rog::declared(cx) {
        Some(rog::mode(cx)?)
    } else {
        None
    };"""
d = """    let interlock = if rog::declared(cx) {
        rog::mode(cx)?
    } else {
        None
    };"""
if c not in m:
    raise SystemExit("rog-relax: the caller is not where it was")
open(mod, "w").write(m.replace(c, d))
print("rog-relax: patched", rog, "and", mod)
