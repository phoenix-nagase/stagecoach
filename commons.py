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
  in the program's headers or units where the text gives one (a scalar, a
  pointer, an array of them with a bound); otherwise it is sized to the
  next name and marked `/* size: to the next name */`;
- a name the C declares part of another object (`PART_NAME`, or the symbol
  of `PART_ASM_NAME`; docs/workflow.md, "C a port can compile") is no
  object of its own and no boundary: `ALIAS_AT(name, object, offset);`
  defines it, on the object its target names;
- a name inside the one before it (a label at a reach into an object) is
  no object of its own; so is a name sized to the next one, or declared
  with a size, that cannot start where it is (an object starts on its
  alignment, below), and the object before it runs on to the next name.
  Where an object names it, `ALIAS_AT(name, object, offset);` defines it
  (after the objects);
- a hole that the alignment does not explain is a common no code names
  (the original linker allocated every common some object declared):
  `int D_<address> BSS; /* named by no code */`.

The declarations read are the program's headers and its C units' own
(`extern` or common, at the top level), commons.c left out. The original
linker put each common on its size rounded up to a power of two, at most 8.
A definition says so by its type: `char`, `short` and `int` for 1, 2 and 4
bytes, a char array (which cc1 puts on a multiple of 4) otherwise, with
`ALIGN8` when it is longer than 4. A common the C declares as a pointer (or
an array of pointers) is `void *` (`void *name[n]`), so that a host with
wider pointers gives it room (docs/port.md in Bellissima); commons.c
includes no header, so the declared type itself is not written. The layout is checked:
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
# `extern [qualifiers] type [*...] [qualifier] name [bound];`, or the same
# without `extern` at the start of a line (a common: a local is indented)
DECL = re.compile(r"^(?:\s*extern\s+)?((?:(?:unsigned|signed|volatile|const|struct)\s+)*)(\w+)"
                  r"\s*(\**)\s*(?:(?:volatile|const)\s+)?(\w+)\s*(\[\s*(\w*)\s*\])?\s*;", re.M)
# `[extern] type (*name)(...);`: a pointer to a function
FUNC_PTR = re.compile(r"^(?:\s*extern\s+)?[\w\s\*]+\(\s*\*\s*(?:volatile\s+)?(\w+)\s*\)\s*\(", re.M)
NOT_TYPES = {"return", "goto", "typedef", "static", "struct", "union", "enum", "else", "case"}
COMMENT = re.compile(r"//[^\n]*|/\*.*?\*/", re.S)


def object_symbols(prog, region=None):
    """({name: largest common size}, {names the objects reach}) of the
    program's C objects (in the reference release's build by default)."""
    size, reached = {}, set()
    region = region or P.reference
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


def declared(texts):
    """{name: (size or None, pointer)} of the declarations in texts: the size
    where the text gives one (a scalar, a pointer, an array of them with a
    bound), and whether the name holds a pointer (or pointers). The first
    declaration with a size wins."""
    out = {}
    for text in texts:
        text = COMMENT.sub(" ", text)
        for quals, base, star, name, brackets, bound in DECL.findall(text):
            if base in NOT_TYPES:
                continue
            size = 4 if star else SCALARS.get(base)
            if size is not None and "struct" in quals and not star:
                size = None
            if size is not None and brackets:
                size = (size * int(bound, 0)
                        if re.fullmatch(r"\d+|0[xX][0-9A-Fa-f]+", bound) else None)
            if name not in out or out[name][0] is None:
                out[name] = (size, bool(star))
        for name in FUNC_PTR.findall(text):
            out.setdefault(name, (4, True))
    return out


PART = re.compile(r"\bPART_NAME\(\s*[^,]+,\s*(\w+),\s*(.+?)\);"
                  r"|\bPART_ASM_NAME(?:_N\(\s*[^,]+,\s*\w+,\s*[^,]+|\(\s*[^,]+,\s*\w+),"
                  r"\s*\"(\w+)\",\s*(.+?)\);")


def parts(texts):
    """{name: object} of the names the C declares as part of another object
    (`PART_NAME`, or `PART_ASM_NAME` with a symbol of its own): the object
    is the first name in the declaration's target."""
    out = {}
    for text in texts:
        for name, target, sym, asm_target in PART.findall(COMMENT.sub(" ", text)):
            name, target = (name, target) if name else (sym, asm_target)
            m = re.search(r"[A-Za-z_]\w*", target)
            if m and m.group(0) != name:
                out[name] = m.group(0)
    return out


def declared_sizes(texts):
    """{name: size} of the declarations in texts whose size the text gives."""
    return {n: size for n, (size, _p) in declared(texts).items() if size is not None}


def align_of(size):
    """The original linker's alignment of a common: its size rounded up to a
    power of two, at most 8."""
    al = 1
    while al < size and al < 8:
        al *= 2
    return al


def definition(name, size, attr, pointer=False):
    """The C that gives a definition that alignment: a scalar for 1, 2 and
    4 bytes, else a char array (cc1 puts one on a multiple of 4) with
    ALIGN8 when it is longer than 4; `void *` (or an array of them) for a
    pointer."""
    if pointer and size == 4:
        return f"void *{name} {attr};"
    if pointer and size % 4 == 0:
        return f"void *{name}[{size // 4}] {attr} ALIGN8;"
    scalar = {1: "char", 2: "short", 4: "int"}.get(size)
    if scalar:
        return f"{scalar} {name} {attr};"
    num = f"0x{size:X}" if size >= 10 else str(size)
    return f"char {name}[{num}] {attr}{' ALIGN8' if size > 4 else ''};"


def layout_names(by_addr, reached):
    """[(address, name)] of the ELF's names {address: [names]} to lay the
    commons out around: a hole's own name (D_<its address>, which an
    earlier commons.c defined and no code reaches) is not one."""
    return [(a, n) for a, ns in by_addr.items() for n in ns
            if n in reached or n != f"D_{a:08X}"]


def commons(names, start, end, sizes, reached, part_of=()):
    """[(name, address, size, note)] for the names [(address, name)] in
    start..end, with a definition for each hole the alignment leaves
    unexplained, and [(name, address)] of the names inside one: those
    part_of (names the C declares part of another object) and the reaches
    the layout finds."""
    inner = [(n, a) for a, n in names if start <= a < end and n in part_of]
    names = sorted((a, n) for a, n in names if start <= a < end and n not in part_of)
    out, at = [], start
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
    paths = sorted(glob.glob(os.path.join(REPO, inc, "*.h")))
    paths += [c for c in sorted(glob.glob(os.path.join(REPO, SRC[args.program], "*.c")))
              if os.path.basename(c) != "commons.c"]
    decl = declared([open(p).read() for p in paths])
    for name, (size, _p) in decl.items():
        if size is not None:
            sizes.setdefault(name, size)
    pointers = {n for n, (_s, p) in decl.items() if p}
    part_of = parts([open(p).read() for p in paths])
    names = layout_names(by_addr, reached)
    bad = 0
    for i in range(0, len(args.ranges), 3):
        section, start, end = args.ranges[i], int(args.ranges[i + 1], 16), int(args.ranges[i + 2], 16)
        if section not in (".sbss", ".bss"):
            ap.error(f"{section}: .sbss or .bss")
        attr = "SBSS" if section == ".sbss" else "BSS"
        defs, inner = commons(names, start, end, sizes, reached, part_of)
        print(f"/* {section}, from 0x{start:08X}. */")
        for n, a, size, note in defs:
            print(definition(n, size, attr, n in pointers) + (f" /* {note} */" if note else ""))
        where = {o: oa for o, oa, _s, _n in defs}
        for n, a in sorted(inner, key=lambda x: x[1]):
            if n not in reached:
                continue
            if part_of.get(n) in where:
                # the object the declaration names, even past its end
                obj, oa = part_of[n], where[part_of[n]]
            else:
                obj, oa = next((o, oa) for o, oa, size, _ in defs if oa <= a < oa + size)
            off = a - oa
            print(f"ALIAS_AT({n}, {obj}, {f'0x{off:X}' if off >= 10 else off});")
        for e in layout_errors(start, end, defs):
            print(e, file=sys.stderr)
            bad = 1
    return bad


if __name__ == "__main__":
    sys.exit(main())
