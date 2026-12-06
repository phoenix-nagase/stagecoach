#!/usr/bin/env python3
"""Write the definitions that place a program's commons where retail has them.

    tools/commons.py -p dat01 .sbss 0x80182AF0 0x80182AF8 .bss 0x801EB630 0x801ECF38
    tools/commons.py -p dat00 -r jpn .bss START END     # another release's build

A common is a variable declared without `static`, `extern` or an initialiser
(`int x;`). The original linker allocated the commons after every object's
own cleared data, in an order no other linker repeats, so a program's
`commons.c` defines them instead, by name and size, in retail's order
(FAKE(link); docs/workflow.md, "Cleared data"). This reads the linked ELF
(the commons still labels in raw pieces), the C objects and the program's
headers, and for each range of a section (`.sbss` or `.bss`, START to END)
prints one definition per common, in retail's order, with the attribute
macro of its section (`SBSS`, `BSS`; commons.c defines them):

- a name some object declares common has the largest size declared;
- a name the objects only reach (`extern`) has the size of its declaration
  in the program's headers where the text gives one (a scalar, a pointer,
  an array of them with a bound); otherwise it is sized to the next name
  and marked `/* size: to the next name */`;
- a name inside the one before it (a label at a reach into an object) is
  no object of its own; so is a name sized to the next one, or declared
  with a size, that cannot start where it is (an object starts on its
  alignment, below), and the object before it runs on to the next name.
  Where an object names it, `ALIAS_AT(name, object, offset);` defines it
  (after the objects);
- a hole that the alignment does not explain is a common no code names
  (the original linker allocated every common some object declared):
  `int D_<address> BSS; /* named by no code */`.

The original linker put each common on its size rounded up to a power of
two, at most 8. A definition says so by its type: `char`, `short` and `int`
for 1, 2 and 4 bytes, a char array (which cc1 puts on a multiple of 4)
otherwise, with `ALIGN8` when it is longer than 4. The layout is checked:
every name that would not land at its address in retail, and an end past
END, is reported on stderr, with exit status 1. Run make first.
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


def align_of(size):
    """The original linker's alignment of a common: its size rounded up to a
    power of two, at most 8."""
    al = 1
    while al < size and al < 8:
        al *= 2
    return al


def definition(name, size, attr):
    """The C that gives a definition that alignment: a scalar for 1, 2 and
    4 bytes, else a char array (cc1 puts one on a multiple of 4) with
    ALIGN8 when it is longer than 4."""
    scalar = {1: "char", 2: "short", 4: "int"}.get(size)
    if scalar:
        return f"{scalar} {name} {attr};"
    num = f"0x{size:X}" if size >= 10 else str(size)
    return f"char {name}[{num}] {attr}{' ALIGN8' if size > 4 else ''};"


def commons(names, start, end, sizes, reached):
    """[(name, address, size, note)] for the names [(address, name)] in
    start..end, with a definition for each hole the alignment leaves
    unexplained, and [(name, address)] of the names inside one."""
    names = sorted((a, n) for a, n in names if start <= a < end)
    out, inner, at = [], [], start
    for i, (a, n) in enumerate(names):
        if a < at:
            inner.append((n, a))
            continue
        nxt = next((b for b, m in names[i + 1:] if b > a and m in reached), end)
        if n in sizes:
            size, note = sizes[n], ""
        else:
            size, note = nxt - a, "size: to the next name"
        if a % align_of(size) and out:
            # not where an object of that size starts: a reach into the
            # object before it, which runs on to the next name (and is
            # itself a reach into the one before it if it cannot start
            # where it is with that size)
            inner.append((n, a))
            while True:
                p, pa, _, _ = out.pop()
                if pa % align_of(nxt - pa) == 0 or not out:
                    break
                inner.append((p, pa))
            out.append((p, pa, nxt - pa, "size: to the next name"))
            at = nxt
            continue
        want = align_of(size)
        if at < a and (at + want - 1) & ~(want - 1) != a:
            # a hole the alignment does not explain: commons no code names,
            # each on its own alignment
            hole = at if a - at < 4 else (at + 3) & ~3
            while hole < a:
                size_h = a - hole
                if size_h > 4 and hole % 8:
                    size_h = 8 - hole % 8 if hole % 4 else 4
                out.append((f"D_{hole:08X}", hole, size_h, "named by no code"))
                hole += size_h
        out.append((n, a, size, note))
        at = a + size
    return out, inner


def layout_errors(start, end, defs):
    """[text] for each definition the alignment would misplace."""
    errs, at = [], start
    for n, a, size, _ in defs:
        al = align_of(size)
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
    ap.add_argument("-r", "--region", default=P.reference,
                    help="the release whose build to read (default: the reference)")
    ap.add_argument("ranges", nargs="+", help="SECTION START END ...")
    args = ap.parse_args(argv)
    if len(args.ranges) % 3:
        ap.error("ranges come in threes: SECTION START END")
    by_addr, _ = elf_symbols(args.program, args.region)
    sizes, reached = object_symbols(args.program, args.region)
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
        attr = "SBSS" if section == ".sbss" else "BSS"
        defs, inner = commons(names, start, end, sizes, reached)
        print(f"/* {section}, from 0x{start:08X}. */")
        for n, a, size, note in defs:
            print(definition(n, size, attr) + (f" /* {note} */" if note else ""))
        for n, a in sorted(inner, key=lambda x: x[1]):
            if n in reached:
                obj, oa = next((o, oa) for o, oa, size, _ in defs if oa <= a < oa + size)
                print(f"ALIAS_AT({n}, {obj}, {a - oa});")
        for e in layout_errors(start, end, defs):
            print(e, file=sys.stderr)
            bad = 1
    return bad


if __name__ == "__main__":
    sys.exit(main())
