#!/usr/bin/env python3
"""Print a program's read-only data in address order with what uses each item.

    tools/analysis/romap.py [program]     (default: the project's default_program)

One line per referenced address in .rodata: kind (T jump table, S string,
D other), size up to the next item, the functions that reference it, and for
a table its address mod 8 and whether a zero word precedes it. Self-contained:
needs only `make` to have run (linked ELF and the extracted image).
"""
import collections, os, struct, sys

if __name__ == "__main__" and sys.argv[1:] in (["-h"], ["--help"]):
    print(__doc__)
    sys.exit(0)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import twins

# Where each program's code starts: its read-only data ends there.
RO_END = {p.name: p.text[0] for p in twins.P.programs.values()}


def load(name=twins.P.default_program):
    p = twins.Program(name, twins.P.reference)
    p.name = name
    refs = collections.defaultdict(set)     # address -> functions
    ops = collections.defaultdict(set)
    fn = {}
    for addr, (size, nm) in sorted(p.funcs.items()):
        s, l, lrel, srel = twins.analyse(p, addr, size)
        w = p.words(addr, size)
        fn[addr] = size
        for i, r in enumerate(srel):
            if r and r[0] in ("gp", "lo"):
                refs[r[1]].add(addr)
                ops[r[1]].add(w[i] >> 26)
    return p, fn, refs, ops


def word(p, x):
    return struct.unpack_from("<I", p.image, x - p.load)[0]


def string(p, x):
    o = x - p.load
    e = p.image.find(b"\0", o)
    t = p.image[o:e]
    if 0 < len(t) < 400 and all(32 <= c < 127 or c in (9, 10) or c >= 0x80 for c in t):
        return t
    return None


def is_table(p, fn, refs, x):
    r = sorted(refs[x])
    if len(r) != 1:
        return False
    f = r[0]
    e = f + fn[f]
    return f <= word(p, x) < e and f <= word(p, x + 4) < e


def table_len(p, fn, f, x, limit):
    n = 0
    e = f + fn[f]
    while x + 4 * n < limit and f <= word(p, x + 4 * n) < e:
        n += 1
    return n


def main():
    name = sys.argv[1] if len(sys.argv) > 1 else twins.P.default_program
    p, fn, refs, ops = load(name)
    items = [x for x in sorted(refs) if p.load <= x < RO_END[name]]
    for i, x in enumerate(items):
        nxt = items[i + 1] if i + 1 < len(items) else RO_END[name]
        r = sorted(refs[x])
        if is_table(p, fn, refs, x):
            n = table_len(p, fn, r[0], x, nxt)
            gap = nxt - (x + 4 * n)
            print("%08X T %4X fn %08X  mod8=%d%s  end+%d" % (
                x, 4 * n, r[0], x % 8, " pad" if word(p, x - 4) == 0 else "", gap))
        else:
            s = string(p, x)
            print("%08X %s %4X fn %s  %s" % (
                x, "S" if s else "D", nxt - x,
                ",".join("%08X" % f for f in r), repr(s.decode("latin1"))[:50] if s else ""))


if __name__ == "__main__":
    main()
