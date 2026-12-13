#!/usr/bin/env python3
"""Two lines that say whether the decoder makes a texture over the display's IOSurface and
whether a present finds one: the guest's Metal creates the texture, and the present names it.

  gpu/host/surface-probe.py REPO_ROOT/work/src/reims-vgpu
"""
import sys

root = sys.argv[1]

path = root + "/crates/reims-vgpu/src/graphics/decode/mod.rs"
s = open(path).read()
a = """            RGFX_CMD_TEXTURE_FROM_IOSURFACE => {
                let Some(m) = read::<RgfxTextureFromIOSurface>(message) else {"""
b = """            RGFX_CMD_TEXTURE_FROM_IOSURFACE => {
                if let Some(named) = read::<RgfxTextureFromIOSurface>(message) {
                    log::warn!(
                        target: "reims_vgpu::graphics",
                        "surface-probe: a texture over surface {} (plane {}, buffer {:#x})",
                        named.iosurface_id,
                        named.plane,
                        named.buffer_obj_id
                    );
                }
                let Some(m) = read::<RgfxTextureFromIOSurface>(message) else {"""
if s.count(a) != 1:
    raise SystemExit("surface-probe: the texture arm is not where it was")
s = s.replace(a, b)
open(path, "w").write(s)

path = root + "/crates/reims-vgpu/src/graphics.rs"
s = open(path).read()
a = "        let found = decoder.surface_present(iosurface_id);"
b = a + """
        log::warn!(
            target: "reims_vgpu::graphics",
            "surface-probe: present of surface {}: a live texture over it: {}",
            iosurface_id,
            found.is_some()
        );"""
if s.count(a) != 1:
    raise SystemExit("surface-probe: surface_present() is not where it was")
s = s.replace(a, b)
open(path, "w").write(s)
print("surface-probe: patched")
