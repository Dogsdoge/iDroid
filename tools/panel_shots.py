#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later

"""Takes pictures of the panel link for a while, on a machine that has no window.

  tools/panel_shots.py DIR SECONDS [--port N] [--every S] [--max N]

Connects to ikernel's panel link (kernel/hostlink.h) as tools/panel.py does, and writes the
newest picture every --every seconds (the first at once, the last at the end) as
DIR/frame-NNN.png, with DIR/summary.txt saying what came: how many pictures, their sizes,
when, and how much of each is not black. A run whose system never swaps still gets the one
picture a new client is given, so the file says whether the framebuffer has anything on it
at all. Written for CI, where there is no app to show the frames.
"""
import hashlib
import os
import signal
import socket
import struct
import sys
import time
import zlib

stop = False  # set by SIGTERM/SIGINT: the boot is over, write what came and go

FRAME, POWER = 0x42464449, 0x57504449
SENSOR_RATE = 0x52534449


def write_png(path, w, h, rgba):
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))
    rows = b"".join(b"\0" + rgba[y * w * 4:(y + 1) * w * 4] for y in range(h))
    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)) +
                chunk(b"IDAT", zlib.compress(rows, 6)) + chunk(b"IEND", b""))


def stats_of(w, h, rgba):
    """How much of the picture is not black: the share of sampled pixels with any channel
    over 8, and the mean of each channel over the sample."""
    step = max(1, (w * h) // 4096)
    total = lit = 0
    sums = [0, 0, 0]
    for i in range(0, w * h, step):
        r, g, b, a = rgba[4 * i:4 * i + 4]
        sums[0] += r
        sums[1] += g
        sums[2] += b
        total += 1
        if r > 8 or g > 8 or b > 8:
            lit += 1
    return lit / max(total, 1), [s / max(total, 1) for s in sums]


def connect(port, deadline):
    last = None
    while time.time() < deadline:
        try:
            s = socket.create_connection(("127.0.0.1", port), timeout=5)
            s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            s.settimeout(1.0)
            return s
        except OSError as e:  # nothing listening yet
            last = e
            time.sleep(0.5)
    raise SystemExit(f"panel link on port {port}: no connection ({last})")


def main(argv):
    global stop
    signal.signal(signal.SIGTERM, lambda *a: globals().__setitem__('stop', True))
    signal.signal(signal.SIGINT, lambda *a: globals().__setitem__('stop', True))
    if len(argv) < 2:
        sys.exit(__doc__)
    out, seconds = argv[0], float(argv[1])
    port, every, most = 27042, 15.0, 40
    i = 2
    while i < len(argv):
        if argv[i] == "--port":
            port = int(argv[i + 1])
        elif argv[i] == "--every":
            every = float(argv[i + 1])
        elif argv[i] == "--max":
            most = int(argv[i + 1])
        else:
            sys.exit(__doc__)
        i += 2
    os.makedirs(out, exist_ok=True)
    start = time.time()
    s = connect(port, start + 60)

    latest = None  # (seq, w, h, rgba, at)
    count = 0
    saved = []
    powers = []
    digested = None
    pending = bytearray()

    def take_from(buf):
        """One message out of buf if there is a whole one; (kind, body, rest)."""
        if len(buf) < 16:
            return None
        magic, a, b, c = struct.unpack("<4I", bytes(buf[:16]))
        if magic == SENSOR_RATE:
            return ("other", None, buf[16:])
        if magic == POWER:
            return ("power", bool(a), buf[16:])
        if magic != FRAME:
            raise SystemExit(f"panel link: unknown message {magic:#x}")
        need = 16 + a * b * 4
        if len(buf) < need:
            return None
        return ("frame", (c, a, b, bytes(buf[16:need])), buf[need:])

    while not stop:
        now = time.time()
        if now - start >= seconds:
            break
        if latest is None or now - latest[4] >= every:
            pass  # (a save is due; the loop below saves once a picture arrives)
        try:
            chunk = s.recv(1 << 20)
            if not chunk:
                break
            pending += chunk
        except socket.timeout:
            chunk = b""
        except OSError:
            break
        while True:
            got = take_from(pending)
            if got is None:
                break
            kind, body, rest = got
            pending = bytearray(rest)
            if kind == "power":
                powers.append((round(time.time() - start, 1), body))
                continue
            if kind != "frame":
                continue
            seq, w, h, px = body
            count += 1
            latest = (seq, w, h, px, time.time())
        # Save the newest picture when one is due.
        if latest and (not saved or time.time() - saved[-1][0] >= every) and len(saved) < most:
            seq, w, h, px, at = latest
            name = os.path.join(out, f"frame-{int(round(at - start)):04d}.png")
            if not os.path.exists(name):
                write_png(name, w, h, px)
                lit, mean = stats_of(w, h, px)
                digest = hashlib.sha256(px).hexdigest()[:16]
                saved.append((time.time(), name, seq, w, h, lit, mean, digest))
                print(f"{name}: frame {seq}, {w}x{h}, lit {lit * 100:.1f}%, mean "
                      f"{mean[0]:.0f}/{mean[1]:.0f}/{mean[2]:.0f}, sha {digest}", flush=True)
        if latest and time.time() - start >= seconds:
            break
    s.close()
    # The last picture, with the name it would have had at its own time.
    if latest:
        seq, w, h, px, at = latest
        last = os.path.join(out, "last.png")
        write_png(last, w, h, px)
        lit, mean = stats_of(w, h, px)
        if not saved or saved[-1][7] != hashlib.sha256(px).hexdigest()[:16]:
            saved.append((time.time(), last, seq, w, h, lit, mean,
                          hashlib.sha256(px).hexdigest()[:16]))
    with open(os.path.join(out, "summary.txt"), "w") as f:
        f.write(f"panel link port {port}, {seconds:g} s, {count} pictures received\n")
        f.write(f"power changes: {powers}\n")
        for t, name, seq, w, h, lit, mean, digest in saved:
            f.write(f"{os.path.basename(name)}: frame {seq}, {w}x{h}, lit {lit * 100:.1f}%, "
                    f"mean {mean[0]:.0f}/{mean[1]:.0f}/{mean[2]:.0f}, sha {digest}\n")
        if not saved:
            f.write("no picture: the link sent none (the system never swapped, or has no panel)\n")
    print(f"{out}: {count} pictures, {len(saved)} saved", flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])
