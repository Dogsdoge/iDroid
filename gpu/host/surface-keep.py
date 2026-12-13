#!/usr/bin/env python3
"""Keeps the textures a compositor draws into an IOSurface, so a present of that surface has
one to show: iOS 16's window server releases its drawable's texture before it swaps, and the
display, which scans the surface out of memory on a phone, is answered "no texture" here.

  gpu/host/surface-keep.py REPO_ROOT/work/src/reims-vgpu
"""
import sys

root = sys.argv[1]
path = root + "/crates/reims-vgpu/src/graphics/decode/mod.rs"
s = open(path).read()

a = """            RGFX_CMD_OBJECT_DESTROY => {
                let Some(m) = read::<RgfxObjectDestroy>(message) else {
                    return Ok(Err(DecodeError::Malformed));
                };"""
b = """            RGFX_CMD_OBJECT_DESTROY => {
                let Some(m) = read::<RgfxObjectDestroy>(message) else {
                    return Ok(Err(DecodeError::Malformed));
                };
                // surface-keep: a texture over an IOSurface is the only picture this display
                // has of it (it scans nothing out of memory). The newest few stay: the guest
                // releases each frame's texture before it swaps the surface it drew in, and a
                // present of a surface with none is refused.
                {
                    use std::sync::Mutex;
                    static KEPT: Mutex<Vec<u64>> = Mutex::new(Vec::new());
                    let over_surface = {
                        let names = self.shared.surfaces.lock();
                        names.by_surface.values().any(|textures| textures.contains(&m.obj_id))
                    };
                    if over_surface {
                        let old = {
                            let mut kept = KEPT.lock().unwrap();
                            kept.push(m.obj_id);
                            if kept.len() > 8 { Some(kept.remove(0)) } else { None }
                        };
                        if let Some(old) = old {
                            if let Err(refusal) = refusals::refusing(|| self.forget_library(old)) {
                                refused_release(old, &refusal);
                            }
                        }
                        return Ok(Ok(()));
                    }
                }"""
if s.count(a) != 1:
    raise SystemExit("surface-keep: the destroy arm is not where it was")
s = s.replace(a, b)
open(path, "w").write(s)
print("surface-keep: patched")
