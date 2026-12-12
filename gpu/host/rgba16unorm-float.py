#!/usr/bin/env python3
"""Mali's blend unit holds no 16-bit UNORM color buffer, so PanVK reports
VK_FORMAT_R16G16B16A16_UNORM without VK_FORMAT_FEATURE_COLOR_ATTACHMENT_BLEND, and
metal2vulkan refuses the window server's downsample passes (downsample_blur_vert_lph,
downsample_4_frag_lph) that blend into one.

The hardware table is the proof: v10's Color Buffer Internal Format enum has sixteen entries,
R8G8B8A8, R10G10B10A2, R8G8B8A2, R4G4B4A4, R5G6B5A0, R5G5B5A1, R16F, RG16F, RGBA16F,
RG11F_B10F and RAW8..RAW128. There is no 16-bit UNORM there to advertise, so patching the
driver's capability list would only lie to the translator.

Hold RGBA16Unorm in R16G16B16A16_SFLOAT instead: a UNORM texel's values, (2^16-1) steps of
[0, 1], are floats, and every use of the format -- the image, its views, the render pass and
the pipeline built against it -- resolves through this one table, so a UNORM image is never
paired with a float attachment.

  gpu/host/rgba16unorm-float.py METAL2VULKAN_SRC
"""
import sys

root = sys.argv[1]
path = root + "/crates/metal2vulkan/src/metal/format/mod.rs"

s = open(path).read()
old = "        P::RGBA16Unorm => one(F::R16G16B16A16_UNORM),"
new = """        // Mali blends no 16-bit UNORM (v10's color buffer formats: R16F, RG16F, RGBA16F,
        // R11F_G11F_B10F and the 8-bit ones), so the format is held as half floats.
        P::RGBA16Unorm => one(F::R16G16B16A16_SFLOAT),"""
if s.count(old) != 1:
    raise SystemExit("rgba16unorm-float: the RGBA16Unorm line is not where it was")
open(path, "w").write(s.replace(old, new))
print("rgba16unorm-float: patched", path)
