"""Where $gp-relative accesses occur and of what kind, to find the -G units.

One-off analysis script written for Ace Combat 2's dat00 (its addresses and
paths are in the code): adapt it for another game. See tools/analysis/README.md.
"""
import pickle,sys
d=pickle.load(open(sys.argv[1],"rb")); del d[0x8001BF2C]
W0,W1=0x800B7088,0x800B8800
def cls(f):
    g=bool(f['gp']); l=any(W0<=a<W1 for a in f['lo'])
    return 'B' if g and l else 'G' if g else 'L' if l else '.'
runs=[]; prev=None
for a in sorted(d):
    c=cls(d[a])
    if c=='.' : 
        if runs: runs[-1][1]=a+d[a]['size']; runs[-1][4]+=1
        else: runs.append([a,a+d[a]['size'],'.',0,1])
        continue
    if runs and runs[-1][2] in (c,'.'):
        runs[-1][1]=a+d[a]['size']; runs[-1][3]+=1; runs[-1][2]=c
    else: runs.append([a,a+d[a]['size'],c,1,0])
for r in runs: print("%08x-%08x %s %3d +%d neutral"%tuple(r))
