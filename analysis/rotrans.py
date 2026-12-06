"""Which functions reference which read-only data.

One-off analysis script written for Ace Combat 2's dat00 (its addresses and
paths are in the code): adapt it for another game. See tools/analysis/README.md.
"""
import pickle,collections,struct
import os; S=os.environ.get("ANALYSIS_DIR", "build/analysis")  # where the other scripts wrote their output
funcs,forb,chunks,refs,seqs=pickle.load(open(S+"/chunks.pkl","rb"))
d=pickle.load(open(S+"/refs2.pkl","rb"))
import os; img=open(os.path.join(os.path.dirname(os.path.abspath(__file__)),"../../disc/usa/dat00.text"),"rb").read()
ops=collections.defaultdict(set)
for a,f in d.items():
    for k,op,x,_ in f['refs']: ops[x].add(op)
def w(x): return struct.unpack_from("<I",img,x-0x80018000)[0]
def istable(x):
    pass
    r=sorted(refs[x]); 
    if len(r)!=1: return False
    f=r[0]; end=f+d[f]['size']
    return f<=w(x)<end and f<=w(x+4)<end
items=[x for x in sorted(refs) if 0x80018000<=x<0x8001BF24]
prev=None
for x in items:
    t=istable(x); r=sorted(refs[x])
    tag="T" if t else "."
    pad=""
    if t: pad=" mod8=%d"%(x%8) + (" pad" if w(x-4)==0 else "")
    if prev and prev[1] and not t:
        print("   ---- table->nontable: table fn %08x, next fn %08x"%(prev[2],r[0]))
    print("%08x %s %08x%s"%(x,tag,r[0],pad))
    prev=(x,t,r[-1])
