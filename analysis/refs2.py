"""Which functions reference which read-only data (per function: gp and lui references).

One-off analysis script written for Ace Combat 2's dat00 (its addresses and
paths are in the code): adapt it for another game. See tools/analysis/README.md.
"""
# per function: list of (kind, op, addr) for gp and lui references
import sys, pickle
import os; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import twins
p = twins.Program("dat00", "usa")
out = {}
for addr, (size, name) in sorted(p.funcs.items()):
    s, l, lrel, srel = twins.analyse(p, addr, size)
    w = p.words(addr, size)
    refs = []
    for i,r in enumerate(srel):
        if r and r[0] in ("gp","lo"):
            refs.append((r[0], w[i]>>26, r[1], addr+4*i))
    calls = [r[1] for r in srel if r and r[0]=="func"]
    out[addr] = dict(size=size, name=name, refs=refs, calls=calls)
pickle.dump(out, open(sys.argv[1], "wb"))
