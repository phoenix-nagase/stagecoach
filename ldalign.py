#!/usr/bin/env python3
"""Align each C object's cleared section in a generated linker script.

Usage: ldalign.py <script.ld> [...] [--align 8] [--section .bss] [--end] [--start]

Sony's linker started every object's `.bss` on a multiple of 8, while the
objects inside the other sections follow each other on multiples of 4. The
script splat writes has one `SUBALIGN` for the whole program, which overrides
what the objects ask for, so it cannot say that. This inserts

    . = ALIGN(8);

above every `<object>.c.o(.bss);` line of a cleared (`NOLOAD`) output
section: the C objects, which the link places and sizes. A raw split of cleared data is left alone, since its size is the
distance to the next piece's address and already holds any such gap. Run it
after every split (the Makefile's `split` target does); a script that has
the lines already is left as it is.

With --end it also puts the line above splat's `<segment>_BSS_END = .;`, the
end of the cleared data (the address the startup code clears to), for a
linker that ended the group on a multiple of 8: once a C object is the last
piece, nothing else holds the padding after it.

With --start it also puts the line above the first `<segment>_..._START = .;`
of each cleared output section, the start of the cleared data, for a linker
that began the group on a multiple of 8: the bytes between the end of the
initialised data and that address then belong to no object (the image's
padding, padimage.py, holds them where they fall inside it).
"""
import argparse
import re
import sys


def aligned(text, align=8, section=".bss", end=False, start=False):
    """text with an ALIGN line above each C object's `section` input (and,
    with end, above the end of the cleared data; with start, above its
    start)."""
    entry = re.compile(r"^(\s*)\S+\.c\.o\(%s\);\s*$" % re.escape(section))
    bss_end = re.compile(r"^(\s*)\w+_BSS_END = \.;\s*$")
    first = re.compile(r"^(\s*)\w+_START = \.;\s*$")
    out, prev, cleared, started = [], "", False, False
    for line in text.splitlines(keepends=True):
        # Only in a cleared (NOLOAD) output section: where the script keeps
        # the cleared sections in the image, an ALIGN after the data would
        # add bytes to it.
        if "(NOLOAD)" in line:
            cleared, started = True, False
        elif line.strip() == "}":
            cleared = False
        m = entry.match(line) if cleared else None
        if not m and end and cleared:
            m = bss_end.match(line)
        if not m and start and cleared and not started:
            m = first.match(line)
        if cleared and first.match(line):
            started = True
        if m:
            want = f"{m.group(1)}. = ALIGN({align});\n"
            if prev != want:
                out.append(want)
        out.append(line)
        prev = line
    return "".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("scripts", nargs="+")
    ap.add_argument("--align", type=lambda x: int(x, 0), default=8)
    ap.add_argument("--section", default=".bss")
    ap.add_argument("--end", action="store_true",
                    help="also align the end of the cleared data (<segment>_BSS_END)")
    ap.add_argument("--start", action="store_true",
                    help="also align the start of the cleared data (its first <segment>_..._START)")
    args = ap.parse_args(argv)
    if args.align <= 0 or args.align & (args.align - 1):
        sys.exit("ldalign.py: --align must be a power of two")
    for path in args.scripts:
        with open(path) as f:
            text = f.read()
        new = aligned(text, args.align, args.section, args.end, args.start)
        if new != text:
            with open(path, "w") as f:
                f.write(new)
    return 0


if __name__ == "__main__":
    sys.exit(main())
