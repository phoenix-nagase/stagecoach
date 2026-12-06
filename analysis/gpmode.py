#!/usr/bin/env python3
"""How each game function of dat00 reaches small data: $gp or lui.

Written for Ace Combat 2 (Bellissima): it reads dat00's yaml and units by
name; adapt it for another game.

    tools/analysis/gpmode.py [--all] [--unit STEM]

Under -G 8 a unit reaches a small variable it declared with a size through
$gp, and one it declared without a size (`extern int X[];`) with lui and a
load or store at %lo. Indexing (lui, addu, load) and taking the address (lui,
addiu) go through lui whatever the declaration, so only plain scalar loads and
stores at a %lo count here. A variable reached both ways in the game shows
which units declared it unsized; lists them by unit file and by function.
Needs only `make` to have run.
"""
import argparse, bisect, collections, os, re, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import twins

REPO = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
GAME_END = 0x8009D5DC
SMALL = (0x800B7088, 0x800B8780)
LS = twins.LOADS_STORES


def units():
    out = []
    for line in open(os.path.join(REPO, "config/usa/dat00.yaml")):
        m = re.match(r"\s*- \[0x([0-9A-F]+), c, (\w+)\]\s*(#\s*between)?", line)
        if m:
            out.append((0x80018000 + int(m.group(1), 16), m.group(2), bool(m.group(3))))
    return out


def scan(p, start, size):
    """(address, mode) for each scalar load/store of small data."""
    w = p.words(start, size)
    hi = {}           # reg -> value, only while it holds an untouched %hi
    out = []
    for x in w:
        op, rs, rt = x >> 26, (x >> 21) & 31, (x >> 16) & 31
        imm = x & 0xFFFF
        simm = imm - 0x10000 if imm & 0x8000 else imm
        dest = None
        if op == 0x0F:
            hi[rt] = imm << 16
            continue
        if op in LS:
            if rs == twins.GP:
                a = (p.gp + simm) & 0xFFFFFFFF
                if SMALL[0] <= a < SMALL[1]:
                    out.append((a, "gp"))
            elif rs in hi:
                a = (hi[rs] + simm) & 0xFFFFFFFF
                if SMALL[0] <= a < SMALL[1]:
                    out.append((a, "lui"))
        if op == 0:
            funct, rd = x & 0x3F, (x >> 11) & 31
            if funct not in (0x08, 0x18, 0x19, 0x1A, 0x1B, 0x11, 0x13, 0x0C, 0x0D):
                dest = rd
        elif op == 3:
            dest = 31
        elif op in twins.WRITES_RT or op == 9:
            dest = rt
        if op == 0x12 and rs in (0, 2):
            dest = rt
        if dest is not None:
            hi.pop(dest, None)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--all", action="store_true", help="also list variables reached one way only")
    ap.add_argument("--unit", help="only variables this unit file reaches")
    a = ap.parse_args()
    p = twins.Program("dat00", "usa")
    us = units()
    starts = [u[0] for u in us]
    unit_of = lambda f: us[bisect.bisect_right(starts, f) - 1]
    use = collections.defaultdict(lambda: collections.defaultdict(set))   # addr -> mode -> funcs
    for f, (size, nm) in sorted(p.funcs.items()):
        if f >= GAME_END:
            continue
        for addr, mode in scan(p, f, size):
            use[addr][mode].add(f)
    for addr in sorted(use):
        m = use[addr]
        if not a.all and len(m) < 2:
            continue
        line = []
        touched = set()
        for mode in ("gp", "lui"):
            byu = collections.defaultdict(list)
            for f in sorted(m.get(mode, ())):
                u = unit_of(f)
                touched.add(u[1])
                byu[u[1] + ("*" if u[2] else "")].append(f)
            line.append("%s: %s" % (mode, "; ".join(
                "%s %s" % (k, " ".join("%08X" % f for f in v)) for k, v in byu.items())))
        if a.unit and a.unit not in touched:
            continue
        print("%08X  %s" % (addr, "  |  ".join(line)))


if __name__ == "__main__":
    main()
