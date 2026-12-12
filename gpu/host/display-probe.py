#!/usr/bin/env python3
"""Two lines that say where a presented frame is lost: the host asks its reader for an image
(an image arrived) and the guest asks the host to present (a present was asked).

  gpu/host/display-probe.py REPO_ROOT
"""
import sys

root = sys.argv[1]
path = root + "/gpu/host/display_out.hpp"
s = open(path).read()

a = """  void note_presented() {
    std::lock_guard<std::mutex> hold(lock_);
    ++presented_;"""
b = """  void note_presented() {
    static int asked = 0;
    if (asked++ < 8) say_("display-probe: a present was asked (%d)", asked);
    std::lock_guard<std::mutex> hold(lock_);
    ++presented_;"""
if s.count(a) != 1:
    raise SystemExit("display-probe: note_presented() is not where it was")
s = s.replace(a, b)

c = """  void image_available() {
    std::unique_lock<std::mutex> hold(lock_);"""
d = """  void image_available() {
    static int arrived = 0;
    if (arrived++ < 8) say_("display-probe: an image arrived (%d)", arrived);
    std::unique_lock<std::mutex> hold(lock_);"""
if s.count(c) != 1:
    raise SystemExit("display-probe: image_available() is not where it was")
s = s.replace(c, d)

open(path, "w").write(s)
print("display-probe: patched", path)
