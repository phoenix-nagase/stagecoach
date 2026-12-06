"""Combine the per-unit constraints into the possible boundary positions.

One-off analysis script written for Ace Combat 2's dat00 (its addresses and
paths are in the code): adapt it for another game. See tools/analysis/README.md.
"""
import pickle,collections,sys
S=sys.argv[1]
d=pickle.load(open(S+"/refs2.pkl","rb")); del d[0x8001BF2C]
import os; img=open(os.path.join(os.path.dirname(os.path.abspath(__file__)),"../../disc/usa/dat00.text"),"rb").read()
funcs=sorted(d)
def isstr(x):
    o=x-0x80018000; e=img.find(b'\0',o); t=img[o:e]
    return 0<len(t)<200 and all(32<=c<127 or c in (9,10) for c in t)
refs=collections.defaultdict(set); ops=collections.defaultdict(set)
for a,f in d.items():
    if a>=0x8009D5DC: continue
    for k,op,x,_ in f['refs']:
        refs[x].add(a); ops[x].add(op)
seqs={}
seqs['rodata']=[x for x in sorted(refs) if 0x80018000<=x<0x8001BF24]
seqs['sdata']=[x for x in sorted(refs) if 0x800B7088<=x<0x800B7930 and isstr(x) and ops[x]=={9}]
seqs['sbss']=[x for x in sorted(refs) if 0x800B7930<=x<0x800B7C08]
merged=[]  # intervals
for name,seq in seqs.items():
    runmax=0
    for x in seq:
        r=sorted(refs[x]); lo,hi=r[0],r[-1]
        merged.append((lo,hi,name,x))
        if runmax>lo: merged.append((lo,runmax,name+"-order",x))
        runmax=max(runmax,hi)
# union-find on function index intervals
idx={a:i for i,a in enumerate(funcs)}
cover=[0]*(len(funcs)+1)
ev=collections.defaultdict(list)
for lo,hi,name,x in merged:
    i,j=idx[lo],idx[hi]
    if j>i:
        cover[i]+=1; cover[j]-=1   # boundary after k for i<=k<j is forbidden
        ev[(i,j)].append((name,x))
forb=[];c=0
for k in range(len(funcs)):
    c+=cover[k]; forb.append(c>0)
# chunks: maximal runs of forbidden boundaries
chunks=[]; start=0
for k in range(len(funcs)):
    if not forb[k]:
        chunks.append((start,k)); start=k+1
pickle.dump((funcs,forb,chunks,dict(refs),seqs),open(S+"/chunks.pkl","wb"))
n=0
for s,e in chunks:
    if e>s:
        n+=1
        print("%08x-%08x %3d functions"%(funcs[s],funcs[e]+d[funcs[e]]['size'],e-s+1))
print("multi-function chunks",n,"total chunks",len(chunks))
