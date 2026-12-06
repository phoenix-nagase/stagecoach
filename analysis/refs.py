"""Which functions reference which read-only data.

One-off analysis script written for Ace Combat 2's dat00 (its addresses and
paths are in the code): adapt it for another game. See tools/analysis/README.md.
"""
import sys, pickle
import os; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import twins
p = twins.Program("dat00", "usa")
out = {}
for addr, (size, name) in sorted(p.funcs.items()):
    s, l, lrel, srel = twins.analyse(p, addr, size)
    gp = [a for r in srel if r and r[0]=="gp" for a in [r[1]]]
    lo = [a for r in srel if r and r[0]=="lo" for a in [r[1]]]
    calls = [a for r in srel if r and r[0]=="func" for a in [r[1]]]
    out[addr] = dict(size=size, name=name, gp=gp, lo=lo, calls=calls)
pickle.dump(out, open(sys.argv[1], "wb"))
print(len(out))
