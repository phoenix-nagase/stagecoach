#!/usr/bin/env python3
"""Wrap a linked flat binary in a PS-X EXE header to produce a bootable image.

Usage: mkexe.py <payload.bin> <out.exe> --entry <address> --addr <load address>
                --region <boot file prefix> [--sp <address>] [--gp <address>]
                [--bss-addr <address> --bss-size <bytes>]

--region picks the header's area string by boot file prefix (SLUS, SCES, ...;
psxexe.py). --sp defaults to 0x801FFFF0, 16 bytes below the top of the 2 MB of
RAM, where PS-X EXEs usually put the stack.
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import psxexe


def auto_int(x):
    return int(x, 0)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("payload")
    ap.add_argument("out")
    ap.add_argument("--entry", type=auto_int, required=True)
    ap.add_argument("--addr", type=auto_int, required=True)
    ap.add_argument("--sp", type=auto_int, default=0x801FFFF0,
                    help="initial stack pointer (default 0x801FFFF0)")
    ap.add_argument("--gp", type=auto_int, default=0)
    ap.add_argument("--region", required=True, choices=sorted(psxexe.REGION_STRINGS),
                    help="the header's area string, by boot file prefix")
    ap.add_argument("--bss-addr", type=auto_int, help="start of the memory cleared on load")
    ap.add_argument("--bss-size", type=auto_int, help="number of bytes cleared on load")
    args = ap.parse_args(argv)
    if (args.bss_addr is None) != (args.bss_size is None):
        ap.error("supply --bss-addr and --bss-size together")
    if args.bss_addr is not None:
        if not all(0 <= n <= 0xFFFFFFFF for n in (args.bss_addr, args.bss_size)):
            ap.error("BSS address and size must fit in unsigned 32-bit fields")
        if args.bss_addr + args.bss_size > 0x100000000:
            ap.error("BSS extends beyond the address space")

    with open(args.payload, "rb") as f:
        payload = f.read()

    # The text size Sony's linker records is the padded image size.
    if len(payload) % 0x800:
        payload += b"\x00" * (0x800 - len(payload) % 0x800)

    header = psxexe.build(
        {
            "pc": args.entry,
            "gp": args.gp,
            "text_addr": args.addr,
            "text_size": len(payload),
            "bss_addr": args.bss_addr or 0,
            "bss_size": args.bss_size or 0,
            "sp_addr": args.sp,
        },
        psxexe.REGION_STRINGS[args.region],
    )
    with open(args.out, "wb") as f:
        f.write(header)
        f.write(payload)
    print(f"{args.out}: {len(header) + len(payload)} bytes "
          f"(header 0x800 + image 0x{len(payload):X})")


if __name__ == "__main__":
    import _venv
    _venv.reexec()
    main()
