"""Where $gp-relative accesses occur and of what kind, to find the -G units.

One-off analysis script written for Ace Combat 2's dat00 (its addresses and
paths are in the code): adapt it for another game. See tools/analysis/README.md.
"""
import pickle,sys
d=pickle.load(open(sys.argv[1],"rb"))
GP=0x800B7088
allgp=[a for f in d.values() for a in f['gp']]
print("gp accesses",len(allgp),"distinct",len(set(allgp)),"range %x-%x"%(min(allgp),max(allgp)))
# Runs: classify each function gp / lui-data / none
DATA0=0x800AA874
def cls(f):
    if f['gp']: return 'G'
    # lui accesses to small-looking data?
    if [a for a in f['lo'] if a>=DATA0]: return 'L'
    return '.'
prev=None; start=None; n=0
runs=[]
for a in sorted(d):
    c=cls(d[a])
    if c!=prev:
        if prev: runs.append((start,a,prev,n))
        prev=c; start=a; n=0
    n+=1
runs.append((start,a+d[a]['size'],prev,n))
for r in runs: print("%08x-%08x %s %d"%r)
