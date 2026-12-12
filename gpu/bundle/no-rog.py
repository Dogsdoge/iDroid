#!/usr/bin/env python3
"""The bundle answers no raster order groups, because this driver has no fragment-shader
interlock (the translator refuses such a pipeline: lower/fragment/rog.rs). QuartzCore's iOS 16
inplace_copy_lph uses one; Metal apps check this property before using [[raster_order_group]],
so the answer decides whether the window server has a path without it.

  gpu/bundle/no-rog.py GUEST_BUNDLE_SRC/RgfxMetalDevice.mm
"""
import sys

p = sys.argv[1]
s = open(p).read()
a = """- (BOOL)areRasterOrderGroupsSupported
{
	return _caps.valid() && _caps.flag(kRgfxFlagAreRasterOrderGroupsSupported);
}"""
b = """- (BOOL)supportsRasterOrderGroups
{
	return _caps.spiFeature(kRgfxSpiRasterOrderGroups);
}"""
if a not in s or b not in s:
    raise SystemExit("no-rog: the two answers are not where they were")
s = s.replace(a, """- (BOOL)areRasterOrderGroupsSupported
{
	return NO;  // no fragment-shader interlock on this driver (FIND-20261212-IOS16-GUEST-BUNDLE)
}""")
s = s.replace(b, """- (BOOL)supportsRasterOrderGroups
{
	return NO;
}""")
open(p, "w").write(s)
print("no-rog: patched", p)
