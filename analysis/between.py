#!/usr/bin/env python3
"""Evidence on the "between" files of dat00: where their functions belong.

Written for Ace Combat 2 (Bellissima): it reads dat00's yaml and units by
name; adapt it for another game.

    tools/analysis/between.py [--data] [STEM ...]

For each file marked `# between` in config/usa/dat00.yaml, lists the
positions a boundary could take from the end of the unit before to the start
of the unit after, and for each position the items that rule a boundary there
out (statics in .sbss and .bss, read-only data, small string literals, and
with --data initialised data, an assumption: docs/dat00.md). Then the calls
between the file and its neighbours: functions of the file called from one
neighbour only, and functions of a neighbour called only from the file.
Last, the inline expansions that cross one of the file's edges (inlines.py):
a function nothing calls whose body a later function holds puts both, and
all between, in one object.
Needs only `make` to have run.
"""
import argparse, bisect, collections, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import units, gpmode, inlines


def calls(p, refs):
    out = collections.defaultdict(set)      # callee -> callers
    refs_of = collections.defaultdict(set)
    for x, r in refs.items():
        if x in p.funcs:
            for f in r:
                refs_of[f].add(x)
    for f, (size, nm) in p.funcs.items():
        for x in p.words(f, size):
            if x >> 26 in (2, 3):         # jal, or j as a tail call
                t = ((f & 0xF0000000) | ((x & 0x3FFFFFF) << 2))
                if t in p.funcs and t != f:
                    out[t].add(f)
        for x in refs_of.get(f, ()):         # address taken (lui/addiu)
            out[x].add(f)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", action="store_true", help="also initialised data (an assumption)")
    ap.add_argument("stems", nargs="*")
    a = ap.parse_args()
    p, fn, funcs, idx, refs, why, seps, seqs, table = units.solve(True, use_data=a.data)
    us = gpmode.units()
    starts = [u[0] for u in us]
    unit_of = lambda f: us[bisect.bisect_right(starts, f) - 1][1]
    cl = calls(p, refs)
    game = {f: fn[f] for f in funcs}
    words_of = lambda f: p.words(f, game[f])
    reached = inlines.callers(game, words_of, p.image, p.load)
    shapes = {f: inlines.shape(words_of(f)) for f in funcs}
    free = {f for f in funcs if not reached.get(f)}
    held = [(f, g) for f, g, _ in inlines.expansions(shapes, free)]
    for i, (start, stem, btw) in enumerate(us):
        if not btw or (a.stems and stem not in a.stems):
            continue
        prev, nxt = us[i - 1][1], us[i + 1][1]
        end = us[i + 1][0]
        inside = [f for f in funcs if start <= f < end]
        print("== %s (%d functions) between %s and %s" % (stem, len(inside), prev, nxt))
        k0 = idx[inside[0]] - 1           # the boundary at the file's start
        for k in range(k0, idx[inside[-1]] + 1):
            at = funcs[k] + fn[funcs[k]]
            r = why.get(k)
            print("  %08X %s" % (at, "excluded: " + r[0] if r else "open"))
        for f in inside:
            by = cl.get(f, set())
            us_ = sorted({unit_of(c) for c in by})
            print("  %08X called from %s" % (f, ", ".join(
                "%s(%d)" % (u, sum(1 for c in by if unit_of(c) == u)) for u in us_) or "-"))
        tally = collections.Counter()
        for f in inside:
            out = {unit_of(c) for c in cl.get(f, ())} - {stem}
            tally[prev if out == {prev} else nxt if out == {nxt} else
                  "none" if not out else "other"] += 1
        print("  outside callers: only %s %d, only %s %d, none %d, other or several %d" % (
            prev, tally[prev], nxt, tally[nxt], tally["none"], tally["other"]))
        for nb in (prev, nxt):
            nbf = [f for f in funcs if unit_of(f) == nb]
            only = [f for f in nbf if {unit_of(c) for c in cl.get(f, ())} - {nb} == {stem}]
            print("  %s functions whose only outside caller is %s: %s" % (
                nb, stem, " ".join("%08X" % f for f in only) or "-"))
        print("  nothing calls: %s" % (" ".join("%08X" % f for f in inside if f in free) or "-"))
        for f, g in held:
            if unit_of(f) != unit_of(g) and stem in (unit_of(f), unit_of(g)):
                print("  %08X (%s), which nothing calls, is expanded in %08X (%s): one object" % (
                    f, unit_of(f), g, unit_of(g)))


if __name__ == "__main__":
    main()
