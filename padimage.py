#!/usr/bin/env python3
"""Pad a linked flat binary with zeros to a whole number of CD sectors.

Usage: padimage.py <image> [--sector 0x800]

A PS-X EXE's text is stored in whole 2048-byte sectors, so the image on the
disc ends in zeros that belong to no section: the link's cleared sections
(.sbss, .bss) are not loaded, and `objcopy -O binary` stops at the last
initialised byte. This writes the padding in place, so the image the build
compares with the disc's (tools/verify.py) is the build's own, with no zeros
taken from the target. A file that is already whole is left untouched.
"""
import argparse
import sys


def padded(data, sector=0x800):
    """data with zeros appended up to a multiple of sector."""
    return data + b"\x00" * (-len(data) % sector)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("image")
    ap.add_argument("--sector", type=lambda x: int(x, 0), default=0x800)
    args = ap.parse_args(argv)
    if args.sector <= 0:
        sys.exit("padimage.py: --sector must be positive")
    with open(args.image, "rb") as f:
        data = f.read()
    out = padded(data, args.sector)
    if len(out) != len(data):
        with open(args.image, "ab") as f:
            f.write(out[len(data):])
    return 0


if __name__ == "__main__":
    sys.exit(main())
