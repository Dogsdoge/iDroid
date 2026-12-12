#!/usr/bin/env python3
# Prints the dyld cache header fields that say where a slide table is, and the entries of
# the mapping-with-slide table: .github/workflows/ios16-probe.yml runs it on a fwprep root.
import glob, os, struct, sys

def u32(b, o): return struct.unpack_from('<I', b, o)[0]
def u64(b, o): return struct.unpack_from('<Q', b, o)[0]

d = sys.argv[1]
for p in sorted(glob.glob(os.path.join(d, 'dyld_shared_cache_arm64*'))):
    with open(p, 'rb') as f:
        b = f.read(0x1000)
    name = os.path.basename(p)
    size = os.path.getsize(p)
    print(name, size, 'maps', (u32(b,0x10), u32(b,0x14)), 'slide', (u64(b,0x38), u64(b,0x40)),
          'withSlide', (u32(b,0x138), u32(b,0x13c)))
    ws, wc = u32(b,0x138), u32(b,0x13c)
    for i in range(min(wc, 4)):
        at = ws + i*56
        if at + 56 > len(b):
            print('  entry', i, 'beyond the read'); continue
        words = struct.unpack_from('<7Q', b, at)
        maxp, initp = struct.unpack_from('<II', b, at+48)
        print('  entry %d:' % i, ' '.join('%#x' % w for w in words), 'max %d init %d' % (maxp, initp))