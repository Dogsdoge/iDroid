#!/usr/bin/env python3
"""The bundle drops the raster order group metadata it reads out of a metallib's argument
descriptors: this driver has no fragment-shader interlock, and the translator refuses a
pipeline whose function names a group (metal2vulkan lower/fragment/rog.rs). QuartzCore's iOS 16
inplace_copy_lph names one, and building its state is what stops the window server.

  gpu/bundle/no-rog-air.py GUEST_BUNDLE_SRC/RgfxAirArguments.cpp
"""
import sys

p = sys.argv[1]
s = open(p).read()
a = """			if (!mdUnsigned(m, *node, i + 1, out.rasterOrderGroup))
				return false;
			out.hasRasterOrderGroup = true;"""
b = """				if (!mdUnsigned(m, *node, i + 1, member.rasterOrderGroup))
					return false;
				member.hasRasterOrderGroup = true;"""
if a not in s or b not in s:
    raise SystemExit("no-rog-air: the two groups are not where they were")
s = s.replace(a, """			if (!mdUnsigned(m, *node, i + 1, out.rasterOrderGroup))
				return false;
			out.hasRasterOrderGroup = false;  // no fragment-shader interlock (FIND-20261212)""")
s = s.replace(b, """				if (!mdUnsigned(m, *node, i + 1, member.rasterOrderGroup))
					return false;
				member.hasRasterOrderGroup = false;  // no fragment-shader interlock (FIND-20261212)""")
open(p, "w").write(s)
print("no-rog-air: patched", p)
