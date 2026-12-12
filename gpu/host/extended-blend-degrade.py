#!/usr/bin/env python3
"""A device whose blend unit cannot blend a format still gets the pass, without the blend.

metal2vulkan holds Apple's extended-range attachments in a UNORM image (BGRA10_XR and
BGR10_XR, metal::format::FormatEmulation::ExtendedRangeUnorm) and builds their blend from
constant factors (pipeline::extended_blend), so the device must blend that holding format.
Mali's blend unit has no 16-bit UNORM color buffer at all -- v10's Color Buffer Internal Format
enum holds R8G8B8A8, R10G10B10A2, R8G8B8A2, R4G4B4A4, R5G6B5A0, R5G5B5A1, R16F, RG16F, RGBA16F,
RG11F_B10F and RAW8..RAW128 -- so PanVK reports VK_FORMAT_R16G16B16A16_UNORM without
color-attachment blending and the window server's downsample passes (downsample_blur_vert_lph,
downsample_4_frag_lph) are refused.

Here that pass keeps running with the blend dropped: the fragment writes its own value and the
previous contents are not read. That is a degrade, not Metal's answer, and the log says so under
the marker extended-blend-degrade; the proper answer is a float holding format the blend unit has.

  gpu/host/extended-blend-degrade.py REIMS_VGPU_SRC METAL2VULKAN_SRC
"""
import sys

rvg, m2v = sys.argv[1], sys.argv[2]
path = m2v + "/crates/metal2vulkan/src/pipeline/link/graphics.rs"
s = open(path).read()

old = """                        let mut usages = BTreeSet::from([FormatUsage::ColorAttachment]);
                        if blend.is_some() {
                            usages.insert(FormatUsage::ColorAttachmentBlend);
                        }
                        let format = vk_format(a.pixel_format, &usages, p)?.format;"""
new = """                        let mut usages = BTreeSet::from([FormatUsage::ColorAttachment]);
                        let held = vk_format(a.pixel_format, &usages, p)?.format;
                        let mut blend = blend;
                        if blend.is_some() {
                            if p.supports_format(held, FormatUsage::ColorAttachmentBlend) {
                                usages.insert(FormatUsage::ColorAttachmentBlend);
                            } else {
                                // The blend unit holds no such buffer (Mali has no 16-bit UNORM
                                // color buffer): the pass runs with its own value only.
                                eprintln!(
                                    "extended-blend-degrade: metal format {} held as {:?} does not blend",
                                    a.pixel_format.as_raw(),
                                    held
                                );
                                blend = None;
                            }
                        }
                        let format = vk_format(a.pixel_format, &usages, p)?.format;"""
if s.count(old) != 1:
    raise SystemExit("extended-blend-degrade: the extended attachment is not where it was")
open(path, "w").write(s.replace(old, new))
print("extended-blend-degrade: patched", path)
