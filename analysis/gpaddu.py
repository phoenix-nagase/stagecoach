"""Where $gp-relative accesses occur and of what kind, to find the -G units.

One-off analysis script written for Ace Combat 2's dat00 (its addresses and
paths are in the code): adapt it for another game. See tools/analysis/README.md.
"""
import sys, collections
import os; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import twins
p = twins.Program("dat00", "usa")
n=0
for addr,(size,name) in sorted(p.funcs.items()):
    if addr==0x8001BF2C: continue
    w=p.words(addr,size)
    for i,x in enumerate(w):
        op,rs,rt,rd=x>>26,(x>>21)&31,(x>>16)&31,(x>>11)&31
        if op==0 and (rs==28 or rt==28) and (x&0x3f) in (0x21,0x20,0x25):
            n+=1
            if n<30: print("%08x %08x %08x"%(addr,addr+4*i,x))
print(n)
