"""Where $gp-relative accesses occur and of what kind, to find the -G units.

One-off analysis script written for Ace Combat 2's dat00 (its addresses and
paths are in the code): adapt it for another game. See tools/analysis/README.md.
"""
import sys, collections
import os; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import twins
p = twins.Program("dat00", "usa")
ops=collections.Counter(); addi=[]
names={0x20:'lb',0x21:'lh',0x23:'lw',0x24:'lbu',0x25:'lhu',0x28:'sb',0x29:'sh',0x2b:'sw',9:'addiu',0x32:'lwc2',0x3a:'swc2',0x22:'lwl',0x26:'lwr',0x2a:'swl',0x2e:'swr'}
for addr,(size,name) in sorted(p.funcs.items()):
    if addr==0x8001BF2C: continue
    w=p.words(addr,size)
    for i,x in enumerate(w):
        op,rs,rt=x>>26,(x>>21)&31,(x>>16)&31
        if rs==28 and op in names:
            ops[names[op]]+=1
            if op in (9,0x22,0x26,0x2a,0x2e,0x32,0x3a):
                a=(p.gp+twins.sext16(x&0xffff))&0xffffffff
                addi.append((addr,addr+4*i,names[op],a))
print(ops)
for r in addi: print("%08x %08x %s %08x"%r)
