#!/usr/bin/env python3
"""Write the definitions that place a program's commons where retail has them.

    tools/commons.py -p dat01 .sbss 0x80182AF0 0x80182AF8 .bss 0x801EB630 0x801ECF38

A common is a variable declared without `static`, `extern` or an initialiser
(`int x;`). The original linker allocated the commons after every object's
own cleared data, in an order no other linker repeats, so a program's
`commons.c` defines them instead, by name and size, in retail's order
(FAKE(link); docs/workflow.md, "Cleared data"). This reads the linked ELF
(the commons still labels in raw pieces), the C objects and the program's
headers, and for each range of a section (`.sbss` or `.bss`, START to END)
prints one line per common, `SMALL_COMMON(name, size);` in `.sbss`,
`COMMON(name, size);` in `.bss`:

- a name some object declares common has the largest size declared;
- a name the objects only reach (`extern`) has the size of its declaration
  in the program's headers where the text gives one (a scalar, a pointer,
  an array of them with a bound); otherwise it is sized to the next name
  and marked `/* size: to the next name */`;
- a name inside the one before it (a label the split put at a reach into
  an object) is left out, and listed on stderr if an object names it;
- a hole that the alignment does not explain is a common no code names
  (the original linker allocated every common some object declared):
  `COMMON(D_<address>, size); /* named by no code */`.

The layout is the macros' (in `.bss` an object of 8 bytes or more on a
multiple of 8, a smaller one on a multiple of 4; a 1- or 2-byte one, and
any in `.sbss`, on its size up to 4). It reports on stderr every name that
would not land at its address in retail, and an end past END, with exit
status 1. Run make first.
"""
import argparse
import glob
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from datac import CROSS, P, REPO, SRC, elf_symbols, env  # noqa: E402

SCALARS = {"char": 1, "short": 2, "int": 4, "long": 4, "float": 4, "s8": 1, "u8": 1,
           "s16": 2, "u16": 2, "s32": 4, "u32": 4}
# `extern [qualifiers] type [*] name [bound];`
DECL = re.compile(r"^\s*extern\s+((?:(?:unsigned|signed|volatile|const|struct)\s+)*)(\w+)"
                  r"\s*(\*?)\s*(?:volatile\s+)?(\w+)\s*(\[\s*(\w*)\s*\])?\s*;", re.M)


def object_symbols(prog, region="usa"):
    """({name: largest common size}, {names the objects reach}) of the
    program's C objects."""
    size, reached = {}, set()
    for o in sorted(glob.glob(os.path.join(REPO, "build", region, SRC[prog], "*.c.o"))):
        r = subprocess.run([CROSS + "readelf", "-sW", o], capture_output=True, text=True, env=env())
        for line in r.stdout.splitlines():
            c = line.split()
            if len(c) < 8 or not c[0].endswith(":"):
                continue
            if c[6] == "COM":
                size[c[7]] = max(size.get(c[7], 0), int(c[2]))
                reached.add(c[7])
            elif c[6] == "UND":
                reached.add(c[7])
    return size, reached


def declared_sizes(texts):
    """{name: size} of the `extern` declarations in texts whose size the text
    gives: a scalar, a pointer, an array of them with a bound."""
    out = {}
    for text in texts:
        for quals, base, star, name, brackets, bound in DECL.findall(text):
            size = 4 if star else SCALARS.get(base)
            if size is None or "struct" in quals:
                continue
            if not brackets:
                out[name] = size
            elif re.fullmatch(r"\d+|0[xX][0-9A-Fa-f]+", bound):
                out[name] = size * int(bound, 0)
    return out


def align_of(section, size):
    if size < 4:
        return 2 if size == 2 else 1
    return 8 if section == ".bss" and size >= 8 else 4


def commons(section, names, start, end, sizes, reached):
    """[(name, address, size, note)] for the names [(address, name)] in
    start..end, with a definition for each hole the alignment leaves
    unexplained, and [(name, address)] of the names inside another."""
    names = sorted((a, n) for a, n in names if start <= a < end)
    out, inner, at = [], [], start
    for i, (a, n) in enumerate(names):
        if a < at:
            inner.append((n, a))
            continue
        if n in sizes:
            size, note = sizes[n], ""
        else:
            nxt = next((b for b, m in names[i + 1:] if b > a and m in reached), end)
            size, note = nxt - a, "size: to the next name"
        want = align_of(section, size)
        hole = (at + 3) & ~3
        if at < a and (at + want - 1) & ~(want - 1) != a and hole < a:
            # a hole the alignment does not explain
            out.append((f"D_{hole:08X}", hole, a - hole, "named by no code"))
        out.append((n, a, size, note))
        at = a + out[-1][2]
    return out, inner


def layout_errors(section, start, end, defs):
    """[text] for each definition the macros' alignment would misplace."""
    errs, at = [], start
    for n, a, size, _ in defs:
        al = align_of(section, size)
        at = (at + al - 1) & ~(al - 1)
        if at != a:
            errs.append(f"{n}: laid out at 0x{at:08X}, retail has 0x{a:08X}")
            at = a
        at += size
    if at > end:
        errs.append(f"end: 0x{at:08X}, past 0x{end:08X}")
    return errs


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("-p", "--program", choices=sorted(SRC), default=P.boot.name)
    ap.add_argument("ranges", nargs="+", help="SECTION START END ...")
    args = ap.parse_args(argv)
    if len(args.ranges) % 3:
        ap.error("ranges come in threes: SECTION START END")
    by_addr, _ = elf_symbols(args.program)
    sizes, reached = object_symbols(args.program)
    inc = P.program(args.program).include
    texts = [open(h).read() for h in sorted(glob.glob(os.path.join(REPO, inc, "*.h")))]
    for name, size in declared_sizes(texts).items():
        sizes.setdefault(name, size)
    names = [(a, n) for a, ns in by_addr.items() for n in ns]
    bad = 0
    for i in range(0, len(args.ranges), 3):
        section, start, end = args.ranges[i], int(args.ranges[i + 1], 16), int(args.ranges[i + 2], 16)
        if section not in (".sbss", ".bss"):
            ap.error(f"{section}: .sbss or .bss")
        macro = "SMALL_COMMON" if section == ".sbss" else "COMMON"
        defs, inner = commons(section, names, start, end, sizes, reached)
        print(f"/* {section}, from 0x{start:08X}. */")
        for n, a, size, note in defs:
            num = f"0x{size:X}" if size >= 10 else str(size)
            print(f"{macro}({n}, {num});" + (f" /* {note} */" if note else ""))
        for n, a in inner:
            if n in reached:
                print(f"{n} (0x{a:08X}) is inside the object before it but an object names it",
                      file=sys.stderr)
        for e in layout_errors(section, start, end, defs):
            print(e, file=sys.stderr)
            bad = 1
    return bad


if __name__ == "__main__":
    sys.exit(main())
