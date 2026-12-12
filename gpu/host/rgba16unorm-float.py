#!/usr/bin/env python3
"""Hold RGBA16Unorm as R16G16B16A16_SFLOAT, so a pass can blend into it.

Mali's blend unit has no 16-bit UNORM color buffer format: v10's Color Buffer Internal Format
enum holds R8G8B8A8, R10G10B10A2, R8G8B8A2, R4G4B4A4, R5G6B5A0, R5G5B5A1, R16F, RG16F,
RGBA16F, RG11F_B10F and RAW8..RAW128, and no 16-bit UNORM, so PanVK reports
VK_FORMAT_R16G16B16A16_UNORM without VK_FORMAT_FEATURE_COLOR_ATTACHMENT_BLEND and the window
server's downsample passes are refused.

A UNORM texel's values, (2^16-1) steps of [0, 1], are floats, and every use of the format -- the
image, its views, the render pass and the pipeline built against it -- resolves through this one
table, so a UNORM image is never paired with a float attachment.

The probe below answers whether this build carries the change and whether the translator takes
this path on the device: the marker string is in the library rodata (strings finds it) and the
first call prints "rgba16unorm-float-v1" on stderr.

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
s = s.replace(old, new)

static = """static RGBA16UNORM_FLOAT_V1_SEEN: std::sync::atomic::AtomicBool =
    std::sync::atomic::AtomicBool::new(false);

/// The build marker for gpu/host/rgba16unorm-float.py; a build without the change has no such
/// string in it.
pub const RGBA16UNORM_FLOAT_V1: &str = "rgba16unorm-float-v1";

"""
anchor = "/// The candidates of `pf`, or the refusal for a format without one."
if s.count(anchor) != 1:
    raise SystemExit("rgba16unorm-float: the candidates() doc is not where it was")
s = s.replace(anchor, static + anchor)

entry = """) -> Result<FormatMapping, Error> {
    let (aspects, candidates) = candidates(pf)?;"""
probe = """) -> Result<FormatMapping, Error> {
    if pf == PixelFormat::RGBA16Unorm
        && !RGBA16UNORM_FLOAT_V1_SEEN.swap(true, std::sync::atomic::Ordering::Relaxed)
    {
        eprintln!("{}: vk_format(RGBA16Unorm)", RGBA16UNORM_FLOAT_V1);
    }
    let (aspects, candidates) = candidates(pf)?;"""
if s.count(entry) != 1:
    raise SystemExit("rgba16unorm-float: vk_format() is not where it was")
s = s.replace(entry, probe)

open(path, "w").write(s)
print("rgba16unorm-float: patched", path)
