#!/usr/bin/env python3
"""Prints a Mach-O's architecture, subtype and minimum system version."""
import struct
import sys

b = open(sys.argv[1], "rb").read(0x8000)
magic, cpu, sub = struct.unpack_from("<Iii", b, 0)
off, ncmds = 32, struct.unpack_from("<I", b, 16)[0]
minos = None
for _ in range(ncmds):
    cmd, size = struct.unpack_from("<II", b, off)
    if cmd == 0x32:
        minos = struct.unpack_from("<I", b, off + 12)[0]
    off += size
print("magic 0x%x cpu 0x%x subtype 0x%x minos %s"
      % (magic, cpu & 0xffffffff, sub & 0xffffffff,
         None if minos is None else "%d.%d.%d" % (minos >> 16, (minos >> 8) & 0xff, minos & 0xff)))
