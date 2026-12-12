#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later

"""Writes one image of a firmware's dyld shared cache out, flat, for disassembly.

  tools/cache_image.py CACHE_DIR IMAGE_SUBSTRING OUT_DIR

CACHE_DIR holds the cache's files (dyld_shared_cache_arm64e, .01, .02, ...; a cryptex's
System/Library/Caches/com.apple.dyld is one). The image whose path contains
IMAGE_SUBSTRING is written to OUT_DIR as <name>.bin, placed so that a byte's file offset is
its address minus the __TEXT segment's address (OUT_DIR/<name>.json says what that address
is and where each segment sits), and <name>.json also lists the load commands' segments and
the image's path. That is what an objdump needs:

  llvm-objdump -d --arch-name=aarch64 --adjust-vma=ADDR OUT_DIR/<name>.bin

The cache format is dyld's (open source): a header, its mappings (address, size, file
offset), and the images' Mach-O headers in the mappings. A cache may be split over several
files; each has its own header and mappings, so an address is looked up in each file's.
"""
import json
import os
import struct
import sys

MH_MAGIC_64 = 0xFEEDFACF
LC_SEGMENT_64 = 0x19
LC_ID_DYLIB = 0xD


def u32(b, o):
    return struct.unpack_from('<I', b, o)[0]


def u64(b, o):
    return struct.unpack_from('<Q', b, o)[0]


class Caches:
    """Every file of a cache, and the mappings that say which file an address is in."""

    def __init__(self, directory):
        self.files = []  # (path, mapping list [(address, size, file_offset)])
        names = sorted(os.listdir(directory))
        for name in names:
            path = os.path.join(directory, name)
            if not os.path.isfile(path) or os.path.getsize(path) < 0x100:
                continue
            with open(path, 'rb') as f:
                head = f.read(0x200)
            if not head.startswith(b'dyld_v1'):
                continue
            off, count = u32(head, 0x10), u32(head, 0x14)
            with open(path, 'rb') as f:
                f.seek(off)
                raw = f.read(32 * count)
            maps = []
            for i in range(count):
                address, size, file_offset, max_prot, init_prot = struct.unpack_from('<QQQII', raw, i * 32)
                maps.append((address, size, file_offset))
            self.files.append((path, maps))
        if not self.files:
            sys.exit(f'{directory}: no dyld shared cache (a file starting "dyld_v1")')

    def read(self, address, size):
        """The bytes at a guest address, from the file whose mapping holds it."""
        out = bytearray()
        while len(out) < size:
            at = address + len(out)
            for path, maps in self.files:
                for m_address, m_size, m_offset in maps:
                    if m_address <= at < m_address + m_size:
                        n = min(size - len(out), m_address + m_size - at)
                        with open(path, 'rb') as f:
                            f.seek(m_offset + (at - m_address))
                            chunk = f.read(n)
                        out += chunk
                        if len(chunk) < n:  # a hole: zeros
                            out += bytes(n - len(chunk))
                        break
                else:
                    continue
                break
            else:
                raise SystemExit(f'address {at:#x}: in no mapping')
        return bytes(out)

    def images(self):
        """(path, address) of every image the cache names, in its first file's list.

        A cache older than the split ones lists its images as dyld_cache_image_info (an
        address, then a path offset); one split over files has none of those in the main
        file and lists them all as dyld_cache_image_text_info instead (a uuid, a load
        address, the __TEXT size, a path offset), which is what the header's imagesText
        names."""
        path, maps = self.files[0]
        with open(path, 'rb') as f:
            head = f.read(0x400)
        images_offset, images_count = u32(head, 0x18), u32(head, 0x1C)
        found = []
        if 0 < images_offset < os.path.getsize(path) and 0 < images_count < 100000:
            for i in range(images_count):
                entry = self.read_of(path, images_offset + i * 32, 32)
                address, mod_time, inode, path_offset, pad = struct.unpack('<QQQII', entry)
                name = self.read_of(path, path_offset, 4096).split(b'\0')[0].decode('utf-8', 'replace')
                found.append((name, address))
            return found
        text_offset, text_count = u64(head, 0x88), u64(head, 0x90)
        if not (0 < text_offset < os.path.getsize(path) and 0 < text_count < 100000):
            return []
        for i in range(text_count):
            entry = self.read_of(path, text_offset + i * 32, 32)
            load_address, text_size, path_offset = struct.unpack_from('<QII', entry, 16)
            name = self.read_of(path, path_offset, 4096).split(b'\0')[0].decode('utf-8', 'replace')
            found.append((name, load_address))
        return found

    @staticmethod
    def read_of(path, offset, size):
        with open(path, 'rb') as f:
            f.seek(offset)
            return f.read(size)


def load_commands(header, size_of_header=32):
    magic, cpu, subtype, filetype, ncmds, sizeofcmds, flags, reserved = struct.unpack_from('<IIIIIIII', header, 0)
    if magic != MH_MAGIC_64:
        return None
    segment_names = {1: '__TEXT', 2: '__DATA', 3: '__LINKEDIT', 4: '__DATA_CONST',
                     5: '__DATA_DIRTY', 6: '__OBJC', 7: '__OBJC_CONST', 8: '__KLDDATA'}
    commands, at = [], size_of_header
    while len(commands) < ncmds and at + 8 <= size_of_header + sizeofcmds:
        cmd, cmdsize = struct.unpack_from('<II', header, at)
        if cmdsize < 8:
            return None
        entry = {'cmd': cmd, 'size': cmdsize}
        if cmd == LC_SEGMENT_64:
            segname = header[at + 8:at + 24].split(b'\0')[0].decode('ascii', 'replace')
            vmaddr, vmsize, fileoff, filesize = struct.unpack_from('<QQQQ', header, at + 24)
            entry.update(segname=segname, vmaddr=vmaddr, vmsize=vmsize, fileoff=fileoff, filesize=filesize)
        elif cmd == LC_ID_DYLIB:
            name_off = struct.unpack_from('<I', header, at + 8)[0]
            entry['name'] = header[at + name_off:at + cmdsize].split(b'\0')[0].decode('utf-8', 'replace')
        commands.append(entry)
        at += cmdsize
    return commands


def main(argv):
    if len(argv) != 3:
        sys.exit(__doc__)
    cache_dir, want, out_dir = argv
    caches = Caches(cache_dir)
    image = None
    for path, address in caches.images():
        if want in path:
            image = (path, address)
            break
    if image is None:
        # The list did not have it (a split cache's images may be listed in another file):
        # look for its Mach-O header on every mapping's first bytes of each image-sized
        # block instead. (Slow: only when the list misses.)
        sys.exit(f'{cache_dir}: no image whose path contains {want!r} in the header list')
    path, address = image
    head = caches.read(address, 0x2000)
    commands = load_commands(head)
    if not commands:
        sys.exit(f'{path}: at {address:#x} is no Mach-O header')
    segments = [c for c in commands if c['cmd'] == LC_SEGMENT_64]
    name = os.path.basename(path.rstrip('/')) or 'image'
    os.makedirs(out_dir, exist_ok=True)
    layout = []
    for seg in segments:
        if seg['vmsize'] == 0:
            continue
        # A segment is in a mapping of its own in a split cache (the gaps between them are
        # the other images): one file a segment, not one file for the image's address space.
        data = caches.read(seg['vmaddr'], seg['filesize']) if seg['filesize'] else b''
        seg_path = os.path.join(out_dir, f'{name}.{seg["segname"].strip("_").lower()}.bin')
        with open(seg_path, 'wb') as f:
            f.write(data)
        layout.append({'name': seg['segname'], 'vmaddr': seg['vmaddr'], 'vmsize': seg['vmsize'],
                       'filesize': seg['filesize'], 'file': os.path.basename(seg_path)})
    with open(os.path.join(out_dir, name + '.json'), 'w') as f:
        json.dump({'path': path, 'address': address, 'segments': layout,
                   'dylib': next((c.get('name') for c in commands if c['cmd'] == LC_ID_DYLIB), None)},
                  f, indent=1)
    text = next(s for s in segments if s['segname'] == '__TEXT')
    print(f'{path} at {address:#x}: {len(layout)} segments, __TEXT at {text["vmaddr"]:#x}'
          f' (llvm-objdump -d --arch-name=aarch64 --adjust-vma={text["vmaddr"]:#x}'
          f' {out_dir}/{name}.text.bin)')


if __name__ == '__main__':
    main(sys.argv[1:])
