"""Combine the per-unit constraints into the possible boundary positions.

One-off analysis script written for Ace Combat 2's dat00 (its addresses and
paths are in the code): adapt it for another game. See tools/analysis/README.md.
"""
import pickle,collections,struct
import os; S=os.environ.get("ANALYSIS_DIR", "build/analysis")  # where the other scripts wrote their output
funcs,forb,chunks,refs,seqs=pickle.load(open(S+"/chunks.pkl","rb"))
d=pickle.load(open(S+"/refs2.pkl","rb"))
import os; img=open(os.path.join(os.path.dirname(os.path.abspath(__file__)),"../../disc/usa/dat00.text"),"rb").read()
idx={a:i for i,a in enumerate(funcs)}
end=lambda a:a+d[a]['size']
def st(x):
    o=x-0x80018000; e=img.find(b'\0',o); t=img[o:e]
    return t if 0<len(t)<200 and all(32<=c<127 or c in (9,10) for c in t) else None
def w(x): return struct.unpack_from("<I",img,x-0x80018000)[0]
def istable(x):
    r=sorted(refs[x])
    if len(r)!=1: return False
    f=r[0]; e=end(f)
    return f<=w(x)<e and f<=w(x+4)<e
seps=[]  # (lo_fn, hi_fn, why): a boundary lies after some function k, lo<=k<hi
# duplicated strings
by=collections.defaultdict(list)
for x,r in refs.items():
    if (0x80018000<=x<0x8001BF24 or 0x800B7088<=x<0x800B7930) and st(x) and len(st(x))>1:
        by[st(x)].append((x,sorted(r)))
for t,l in by.items():
    l.sort(key=lambda v:v[1][0])
    for (x1,r1),(x2,r2) in zip(l,l[1:]):
        seps.append((r1[-1],r2[0],"string %r at %08x and %08x"%(t.decode(),x1,x2)))
# table followed by non-table
items=[x for x in sorted(refs) if 0x80018000<=x<0x8001BF24]
for a,b in zip(items,items[1:]):
    if istable(a) and not istable(b):
        seps.append((sorted(refs[a])[-1],sorted(refs[b])[0],"table %08x then data %08x"%(a,b)))
proven={}
for lo,hi,why in sorted(seps):
    if hi<=lo: print("CONFLICT",hex(lo),hex(hi),why); continue
    allowed=[k for k in range(idx[lo],idx[hi]) if not forb[k]]
    if len(allowed)==1:
        b=end(funcs[allowed[0]]); proven.setdefault(b,[]).append(why)
    else:
        print("open %08x..%08x (%d positions) %s"%(lo,hi,len(allowed),why))
print()
for b in sorted(proven): print("PROVEN %08x: %s"%(b,"; ".join(proven[b])))
