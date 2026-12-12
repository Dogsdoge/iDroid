#!/usr/bin/env python3
# Prints the dyld cache header fields that say where a slide table is: the probe step of
# .github/workflows/ios16-probe.yml runs it on a root installed by fwprep.
import glob, os, struct, sys

def u32(b, o): return struct.unpack_from('<I', b, o)[0]
def u64(b, o): return struct.unpack_from('<Q', b, o)[0]

d = sys.argv[1]
for p in sorted(glob.glob(os.path.join(d, 'dyld_shared_cache_arm64*'))):
    with open(p, 'rb') as f:
        b = f.read(0x200)
    name = os.path.basename(p)
    size = os.path.getsize(p)
    print(name, size, 'magic', b[:16], 'maps', (u32(b,0x10), u32(b,0x14)),
          'slide', (u64(b,0x38), u64(b,0x40)), 'withSlide', (u32(b,0x138), u32(b,0x13c)))
    if b[:7] != b'dyld_v1':
        continue
    ws, wc = u32(b,0x138), u32(b,0x13c)
    for i in range(min(wc, 4)):
        e = b[ws + i*56: ws + i*56 + 56]
        if len(e) < 56: break
        addr, sz, foff, sfoff, sfsz, flags, maxp, initp = struct.unpack('<QQQQQQII', e)
        print('  mapping %d: addr %#x size %#x file %#x slide %#x+%#x flags %#x max %d init %d'
              % (i, addr, sz, foff, sfoff, sfsz, flags, maxp, initp))