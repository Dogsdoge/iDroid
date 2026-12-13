#!/usr/bin/env python3
"""Lines that say where a present is refused: whether the display has its present state at
all (the decoder answers invalid without one), and whether a live texture lies over the
surface the present names.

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
                    eprintln!(
                        "surface-probe: a texture over surface {} (plane {}, buffer {:#x})",
                        named.iosurface_id, named.plane, named.buffer_obj_id
                    );
                }
                let Some(m) = read::<RgfxTextureFromIOSurface>(message) else {"""
if s.count(a) != 1:
    raise SystemExit("surface-probe: the texture arm is not where it was")
s = s.replace(a, b)
open(path, "w").write(s)

path = root + "/crates/reims-vgpu/src/graphics.rs"
s = open(path).read()
a = """        let (Some(presented), Some(staging)) =
            (self.presented.get(display), self.colors.get(display))
        else {
            answer.answer(RGFX_STATUS_INVALID_ARGUMENT);
            return;
        };"""
b = """        let (Some(presented), Some(staging)) =
            (self.presented.get(display), self.colors.get(display))
        else {
            eprintln!(
                "surface-probe: present of surface {} on display {}: the display has no present state",
                iosurface_id, display
            );
            answer.answer(RGFX_STATUS_INVALID_ARGUMENT);
            return;
        };"""
if s.count(a) != 1:
    raise SystemExit("surface-probe: the display's state is not where it was")
s = s.replace(a, b)
a = "        let found = decoder.surface_present(iosurface_id);"
b = a + """
        eprintln!(
            "surface-probe: present of surface {}: a live texture over it: {}",
            iosurface_id,
            found.is_some()
        );"""
if s.count(a) != 1:
    raise SystemExit("surface-probe: surface_present() is not where it was")
s = s.replace(a, b)
open(path, "w").write(s)
print("surface-probe: patched")
