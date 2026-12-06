#!/usr/bin/env python3
"""Write a named object's bytes from a program image as a C initialiser list.

    tools/bininc.py IMAGE LOAD_ADDR SYMBOLS NAME [-o OUT]

For a binary object (a compressed picture, a sound bank) that a C file
defines as an array but whose bytes should not be written out in the source:
the C says

    const unsigned char name[] = {
    #include "assets/name.inc"
    };

and the build makes `name.inc` from the user's own image with this tool, so
the object is the C file's and no game data is in the repository.

IMAGE is the program as loaded (no header), LOAD_ADDR the address of its
first byte and SYMBOLS the splat symbol file that pins NAME. The object runs
to its `size:` attribute if the line has one, otherwise to the next address
the file pins, which is where the next object starts; trailing alignment
zeros are then part of the list, as they are of the image.
"""
import argparse
import re
import sys

LINE = re.compile(r"^\s*(\w+)\s*=\s*(0x[0-9A-Fa-f]+)\s*;(.*)$")
SIZE = re.compile(r"\bsize:(0x[0-9A-Fa-f]+|\d+)")


def extent(symbols_text, name):
    """(address, size) of `name`: its size attribute, else up to the next pinned address."""
    addr = size = None
    addrs = set()
    for line in symbols_text.splitlines():
        m = LINE.match(line)
        if not m:
            continue
        a = int(m.group(2), 16)
        addrs.add(a)
        if m.group(1) == name:
            addr = a
            s = SIZE.search(m.group(3))
            size = int(s.group(1), 0) if s else None
    if addr is None:
        raise SystemExit("bininc: %s is not pinned in the symbol file" % name)
    if size is None:
        later = [a for a in addrs if a > addr]
        if not later:
            raise SystemExit("bininc: %s has no size and no symbol after it" % name)
        size = min(later) - addr
    return addr, size


def render(data):
    rows = []
    for i in range(0, len(data), 16):
        rows.append(",".join("0x%02X" % b for b in data[i:i + 16]) + ",")
    return "\n".join(rows) + "\n"


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("image")
    ap.add_argument("load_addr", type=lambda s: int(s, 0))
    ap.add_argument("symbols")
    ap.add_argument("name")
    ap.add_argument("-o", "--output")
    a = ap.parse_args()
    with open(a.symbols) as f:
        addr, size = extent(f.read(), a.name)
    with open(a.image, "rb") as f:
        image = f.read()
    off = addr - a.load_addr
    if off < 0 or off + size > len(image):
        raise SystemExit("bininc: %s (0x%X, 0x%X bytes) is outside the image" % (a.name, addr, size))
    text = render(image[off:off + size])
    if a.output:
        with open(a.output, "w") as f:
            f.write(text)
    else:
        sys.stdout.write(text)


if __name__ == "__main__":
    main()
