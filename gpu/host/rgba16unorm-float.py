#!/usr/bin/env python3
"""Hold RGBA16Unorm as R16G16B16A16_SFLOAT, and report every call the translator makes for it.

Mali's blend unit has no 16-bit UNORM color buffer format (v10's Color Buffer Internal Format:
R8G8B8A8, R10G10B10A2, R8G8B8A2, R4G4B4A4, R5G6B5A0, R5G5B5A1, R16F, RG16F, RGBA16F, RG11F_B10F,
RAW8..RAW128), so PanVK reports VK_FORMAT_R16G16B16A16_UNORM without color-attachment blending.
A UNORM texel is a value of [0, 1] in (2^16-1) steps, which half floats hold, and every use of the
format -- image, views, render pass, pipeline -- resolves through this one table.

The probe prints the calls under the marker rgba16unorm-float-v1: entry with its usages, the
format a call resolves to, and the alternatives a refusal leaves. The window server writes the
library stderr into gpu-host.log, so the lines land there.

  gpu/host/rgba16unorm-float.py METAL2VULKAN_SRC
"""
import sys

root = sys.argv[1]
path = root + "/crates/metal2vulkan/src/metal/format/mod.rs"
s = open(path).read()

old = "        P::RGBA16Unorm => one(F::R16G16B16A16_UNORM),"
new = """        // Mali blends no 16-bit UNORM (v10 color buffer formats: R16F, RG16F, RGBA16F,
        // R11F_G11F_B10F and the 8-bit ones), so the format is held as half floats.
        P::RGBA16Unorm => one(F::R16G16B16A16_SFLOAT),"""
if s.count(old) != 1:
    raise SystemExit("rgba16unorm-float: the RGBA16Unorm line is not where it was")
# The mapping stays as it is: 552 is BGRA10_XR, not this format. The probes stay to show it.

entry = """) -> Result<FormatMapping, Error> {
    let (aspects, candidates) = candidates(pf)?;"""
probe = """) -> Result<FormatMapping, Error> {
    if pf.as_raw() == 552 {
        eprintln!("rgba16unorm-float-v1: enter, usages {:?}", usages);
    }
    let (aspects, candidates) = candidates(pf)?;"""
if s.count(entry) != 1:
    raise SystemExit("rgba16unorm-float: vk_format() is not where it was")
s = s.replace(entry, probe)

ok = """        if missing.is_empty() {
            return Ok(FormatMapping {"""
okp = """        if missing.is_empty() {
            if pf.as_raw() == 552 {
                eprintln!("rgba16unorm-float-v1: ok {:?}", c.format);
            }
            return Ok(FormatMapping {"""
if s.count(ok) != 1:
    raise SystemExit("rgba16unorm-float: the Ok path is not where it was")
s = s.replace(ok, okp)

err = """        return Err(Unsupported::not_implemented(Feature::Format).into());
    }
    Err(Unsupported::needs_any_of(Feature::Format, alternatives).into())"""
errp = """        return Err(Unsupported::not_implemented(Feature::Format).into());
    }
    if pf.as_raw() == 552 {
        eprintln!("rgba16unorm-float-v1: refused, alternatives {:?}", alternatives);
    }
    Err(Unsupported::needs_any_of(Feature::Format, alternatives).into())"""
if s.count(err) != 1:
    raise SystemExit("rgba16unorm-float: the refusal is not where it was")
s = s.replace(err, errp)

open(path, "w").write(s)
print("rgba16unorm-float: patched", path)
