#!/usr/bin/env python3
"""Where dat00's translation units can begin, from the data in link order.

Written for Ace Combat 2 (Bellissima): it knows dat00's layout and addresses;
adapt it for another game.

    tools/analysis/units.py [--bss] [--data] [--plan] [-v]

Combines every constraint docs/dat00.md describes and prints, for each
separation (two functions that cannot share an object), the positions left
for the boundary between them. Supersedes chunks.py and solve.py, which need
intermediate files; this reads only the linked ELF and the extracted image
(run `make` first).

Same unit (no boundary between the functions):
  - a read-only item, a small string literal in .sdata, or a static in .sbss
    is local to its unit, so every function using one is in that unit;
  - those sections are in link order, so an item placed after another but
    used by an earlier function puts everything between in one unit.
Different units (a boundary somewhere between):
  - the same string literal twice;
  - a jump table followed by read-only data that is not a table (under -G a
    unit's tables come last);
  - consecutive jump tables at different addresses mod 8 (each table is
    aligned to 8 bytes from the start of its object's slice, and slices
    start on any multiple of 4).
"""
import argparse, collections, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import romap

GAME_END = 0x8009D5DC
SDATA = (0x800B7088, 0x800B7930)
SBSS = (0x800B7930, 0x800B7C08)
BSS = (0x800B8780, 0x800BBFC0)


DATA = (0x800AA874, 0x800B7088)
# Initialised data that hard evidence shows is used from another unit than
# the one that defines it (it would otherwise join units known to be apart).
SHARED = {0x800AA880, 0x800AA9B4, 0x800ACF08, 0x800B71A8}


def solve(use_bss=False, name="dat00", use_data=False):
    p, fn, refs, ops = romap.load(name)
    ro = (p.load, romap.RO_END[name])
    funcs = sorted(a for a in fn if a < GAME_END and a != 0x8001BF2C)
    idx = {a: i for i, a in enumerate(funcs)}
    refs = {x: {f for f in r if f in idx} for x, r in refs.items()}
    refs = {x: r for x, r in refs.items() if r}
    table = {x for x in refs if ro[0] <= x < ro[1] and romap.is_table(p, fn, refs, x)}
    seqs = {
        "rodata": [x for x in sorted(refs) if ro[0] <= x < ro[1]],
        "sdata": [x for x in sorted(refs) if SDATA[0] <= x < SDATA[1]
                  and romap.string(p, x) and ops[x] == {9}],
        "sbss": [x for x in sorted(refs) if SBSS[0] <= x < SBSS[1]],
    }
    if use_bss:
        seqs["bss"] = [x for x in sorted(refs) if BSS[0] <= x < BSS[1]]
    if use_data:
        seqs["data"] = [x for x in sorted(refs) if DATA[0] <= x < DATA[1] and x not in SHARED]
        seqs["sdata"] = [x for x in sorted(refs) if SDATA[0] <= x < SDATA[1] and x not in SHARED]
    why = collections.defaultdict(list)     # boundary index k (after funcs[k]) -> reasons
    for name_, seq in seqs.items():
        runmax = 0
        for x in seq:
            r = sorted(refs[x])
            lo, hi = r[0], r[-1]
            if hi > lo:
                for k in range(idx[lo], idx[hi]):
                    why[k].append("%s %08X used by %08X..%08X" % (name_, x, lo, hi))
            if runmax > lo:
                for k in range(idx[lo], idx[runmax]):
                    why[k].append("%s %08X (of %08X) follows data of %08X" % (name_, x, lo, runmax))
            runmax = max(runmax, hi)
    seps = []
    by = collections.defaultdict(list)
    for x in seqs["rodata"] + seqs["sdata"]:
        s = romap.string(p, x)
        if s and len(s) > 1:
            by[s].append((x, sorted(refs[x])))
    for t, l in by.items():
        l.sort(key=lambda v: v[1][0])
        for (x1, r1), (x2, r2) in zip(l, l[1:]):
            seps.append((r1[-1], r2[0], "string %r at %08X and %08X" % (t.decode("latin1"), x1, x2)))
    items = [x for x in sorted(refs) if ro[0] <= x < ro[1]]
    for a, b in zip(items, items[1:]):
        fa, fb = sorted(refs[a]), sorted(refs[b])
        if a in table and b not in table:
            seps.append((fa[-1], fb[0], "table %08X then data %08X" % (a, b)))
        elif a in table and b in table:
            e = a + 4 * romap.table_len(p, fn, fa[0], a, b)
            if b - e >= 8 or any(p.image[e - p.load:b - p.load]):
                seps.append((fa[0], fb[0], "table %08X then data %08X that only data points to" % (a, e)))
            elif a % 8 != b % 8:
                seps.append((fa[0], fb[0], "tables %08X and %08X differ mod 8" % (a, b)))
    return p, fn, funcs, idx, refs, why, seps, seqs, table


def runs(p, fn, refs, table, seps_reasons=None):
    """Maximal stretches of jump tables one C file could own: contiguous, in
    function order, each table at a multiple of 8 from the first."""
    out = []
    items = sorted(x for x in refs if p.load <= x < romap.RO_END[p.name]) + [romap.RO_END[p.name]]
    for x in sorted(table):
        f = min(refs[x])
        n = 4 * romap.table_len(p, fn, f, x, items[items.index(x) + 1])
        if out:
            r = out[-1]
            want = r["start"] + ((r["end"] - r["start"] + 7) & ~7)
            if x == want and f >= r["funcs"][-1] and not any(p.image[r["end"] - p.load:x - p.load]):
                r["end"] = x + n
                r["tables"].append(x)
                if f != r["funcs"][-1]:
                    r["funcs"].append(f)
                continue
        out.append(dict(start=x, end=x + n, tables=[x], funcs=[f]))
    return out


def plan(args):
    """Units for the game code so that each owns one stretch of tables."""
    p, fn, funcs, idx, refs, why, seps, seqs, table = solve(args.bss, use_data=args.data)
    end = lambda a: a + fn[a]
    rs = [r for r in runs(p, fn, refs, table) if r["funcs"][0] < GAME_END]
    cands = []
    for lo, hi, reason in sorted(set(seps)):
        allowed = [end(funcs[k]) for k in range(idx[lo], idx[hi]) if k not in why]
        if allowed:
            cands.append((allowed, reason))
    for a, b in zip(rs, rs[1:]):
        fa, fb = a["funcs"][-1], b["funcs"][0]
        best = None
        for allowed, reason in cands:
            if end(fa) <= allowed[0] and allowed[-1] <= fb:
                if best is None or len(allowed) < len(best[0]):
                    best = (allowed, reason)
        a["after"] = best
    for r in rs:
        print("tables %08X-%08X (%d) of %s" % (
            r["start"], r["end"], len(r["tables"]), " ".join("%08X" % f for f in r["funcs"])))
        b = r.get("after")
        if b:
            al = b[0]
            if len(al) == 1:
                print("    boundary %08X: %s" % (al[0], b[1]))
            else:
                n = idx[al[-1]] - idx[al[0]]
                print("    boundary in %08X..%08X (%d positions, %d functions between): %s" % (
                    al[0], al[-1], len(al), n, b[1]))
        elif r is not rs[-1]:
            print("    NO SEPARATION FOUND")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", action="store_true",
                    help="list the stretches of jump tables and the boundary between each two")
    ap.add_argument("--bss", action="store_true", help="also treat .bss as unit-local statics")
    ap.add_argument("--data", action="store_true",
                    help="also take each initialised item (.data, .sdata) to be local to "
                         "the unit of its users: an assumption, not proof")
    ap.add_argument("-v", action="store_true", help="list every candidate position")
    args = ap.parse_args()
    if args.plan:
        return plan(args)
    p, fn, funcs, idx, refs, why, seps, seqs, table = solve(args.bss, use_data=args.data)
    end = lambda a: a + fn[a]
    proven = collections.defaultdict(list)
    for lo, hi, reason in sorted(set(seps)):
        if hi <= lo:
            print("CONFLICT %08X %08X %s" % (lo, hi, reason))
            continue
        allowed = [k for k in range(idx[lo], idx[hi]) if k not in why]
        if not allowed:
            print("CONFLICT (no position) %08X..%08X %s" % (lo, hi, reason))
            for k in range(idx[lo], idx[hi]):
                print("      after %08X: %s" % (funcs[k], why[k][0]))
        elif len(allowed) == 1:
            proven[end(funcs[allowed[0]])].append(reason)
        else:
            print("open %08X..%08X (%d of %d positions) %s" % (
                lo, hi, len(allowed), idx[hi] - idx[lo], reason))
            if args.v or len(allowed) <= 12:
                print("      " + " ".join("%08X" % end(funcs[k]) for k in allowed))
    print()
    for b in sorted(proven):
        print("PROVEN %08X: %s" % (b, "; ".join(proven[b])))
    free = [k for k in range(len(funcs) - 1) if k not in why]
    print("\n%d functions, %d positions not excluded" % (len(funcs), len(free)))


if __name__ == "__main__":
    main()
