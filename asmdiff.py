#!/usr/bin/env python3
"""Side-by-side disassembly of retail and a candidate, aligned by difflib.

    tools/asmdiff.py cand.c 0x80051F30 0x568 [G=8] [program=dat00] [--unit 51B54] [--warnings] [--diff]

--unit names the unit's source file stem for the unit-scoped entries of
config/usa/plain_externs.txt; by default it is the unit that holds the address.
--warnings shows cpp/cc1's header warnings, which are left out by default.
--diff prints only the lines marked * with two lines of context around each
(`...` between stretches), then the summary line.

The two listings are aligned by instruction with a sequence diff (difflib), so
an inserted or deleted instruction shifts nothing after it; lines marked *
differ. Branch targets are masked; a jal/j is compared by its target, so a run
of calls lines up call by call. A word the linker fills in is decided by
trycc.compare_words, the code behind tools/trycc.py: it resolves symbol address
plus addend and counts the word as equal when it gives retail's word; one that
resolves elsewhere is marked `reloc`, and one whose symbol has no known
address is compared by opcode and registers only and counted as unchecked.

The last line is the summary: "words differing" is trycc's count for the same
input (word by word at the same offset, relocations resolved); "retail/built"
are sizes in words; "register-only" counts the differing aligned lines whose
opcode and operand shape are the same and only register numbers differ.
A word relocated to the wrong address shows on the built side with the operand
the linker would have written (its real offset from $gp, say), not the object's
unrelocated `0($gp)`.
Set EXPAND_DIV=1 for a unit assembled with the divide-by-zero check.
"""
import sys, os, struct, subprocess, tempfile, difflib, re
REPO=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO+"/tools")
import _venv
_venv.reexec()
import trycc
argv = sys.argv[:]
unit = None
if "--unit" in argv:
    i = argv.index("--unit"); unit = argv[i+1]; del argv[i:i+2]
diff_only = "--diff" in argv
if diff_only:
    argv.remove("--diff")
if "--warnings" in argv:
    argv.remove("--warnings"); trycc.SHOW_WARNINGS = True
if len(argv) < 4:
    sys.exit(__doc__)
src, addr, size = argv[1], int(argv[2],0), int(argv[3],0)
G = argv[4] if len(argv)>4 else "8"
prog = argv[5] if len(argv)>5 else "dat00"
CROSS=trycc.CROSS
want=open(f"{REPO}/disc/usa/{prog}.text","rb").read()[addr-trycc.PROGRAMS[prog]:][:size]
def dis(b, tmp, name, wrong=()):
    """Normalised instructions: branch targets masked, j/jal keep their target
    (so calls to different functions are different lines), a word relocated to
    the wrong address marked."""
    p=os.path.join(tmp,name); open(p,"wb").write(b)
    out=subprocess.run([CROSS+"objdump","-D","-b","binary","-mmips:3000","-EL","-M","gpr-names=32",p],capture_output=True,text=True).stdout
    res=[]
    for l in out.splitlines():
        m=re.match(r"\s*([0-9a-f]+):\s+[0-9a-f]{8}\s+(.*)",l)
        if m:
            ins=re.sub(r"\s+"," ",m.group(2)).strip()
            ins=re.sub(r"\s*<[^>]*>","",ins)
            if re.match(r"b\w* ",ins): ins=re.sub(r",?\s*(0x)?[0-9a-f]+$",",T",ins)
            if int(m.group(1), 16) // 4 in wrong: ins += " [reloc: wrong address]"
            res.append(ins)
    return res
def shape(ins):
    """Opcode and operand shape with register numbers blanked."""
    return re.sub(r"\b(?:zero|at|v[01]|a[0-3]|t[0-9]|s[0-8]|k[01]|gp|sp|fp|ra)\b|\$\d+","R",
                  ins.replace(" [reloc: wrong address]",""))
trycc.host_check(src)
with tempfile.TemporaryDirectory() as tmp:
    j=lambda n: os.path.join(tmp,n)
    trycc.run([os.path.join(trycc.TOOLCHAIN,"cpp"),"-lang-c","-undef","-D__GNUC__=2","-I"+REPO+"/include",src,j("t.i")])
    trycc.run([os.path.join(trycc.TOOLCHAIN,"cc1"),"-quiet","-O2","-G"+G,j("t.i"),"-o",j("t.s")])
    from ungpopt import drop_externs
    from plainext import names_for, resolve
    lines=drop_externs(open(j("t.s")).readlines(), names_for(prog, resolve(prog, unit, addr)))
    open(j("t.s"),"w").writelines(lines)
    subprocess.run([sys.executable,REPO+"/tools/maspsx/maspsx.py","--aspsx-version=2.34","--dont-expand-li",f"-G{G}"]+(["--expand-div"] if os.environ.get("EXPAND_DIV") else []),stdin=open(j("t.s")),stdout=open(j("t.masm"),"w"),check=True)
    trycc.run([CROSS+"as","-EL","-march=r3000","-mabi=32","-I"+REPO,"-I"+REPO+"/include","-no-pad-sections","-O0","-G"+G,"-o",j("t.o"),j("t.masm")])
    trycc.run([CROSS+"objcopy","-O","binary","--only-section=.text",j("t.o"),j("t.bin")])
    got=open(j("t.bin"),"rb").read()
    elf=trycc.linked_symbols(prog,"usa")
    resolved={}
    rel=trycc.check_relocs(j("t.o"),want,got,addr,prog,trycc.program_symbols(prog,"usa",elf),resolved)
    # The same word-by-word decision trycc.py makes.
    # Like trycc.py, count the alignment padding retail has after the function.
    nxt=trycc.next_function(addr,elf); pad=nxt-(addr+size) if nxt else 0
    full=want
    if 0<pad<=64: full=open(f"{REPO}/disc/usa/{prog}.text","rb").read()[addr-trycc.PROGRAMS[prog]:][:size+pad]
    rows,bad,wrongn,checked,unchecked=trycc.compare_words(full,got,rel)
    g=bytearray(got); wrong=set()
    for off,w,gw,kind,status,detail in rows:
        if status=="wrong": wrong.add(off//4)
        if status in ("wrong","diff") and off in resolved:
            g[off:off+4]=struct.pack("<I",resolved[off])
        elif status in ("reloc","unchecked"):
            g[off:off+4]=w        # resolves to retail's word, or has no address: not a difference
    got=bytes(g)
    a=dis(want,tmp,"w"); b=dis(got,tmp,"g",wrong)
sm=difflib.SequenceMatcher(None,a,b,autojunk=False)
out=[]; nd=0; regonly=0
for op,i1,i2,j1,j2 in sm.get_opcodes():
    if op=="equal":
        for k in range(i2-i1): out.append(f"{(i1+k)*4:4x}  {a[i1+k]:<34} {b[j1+k]}")
    else:
        n=max(i2-i1,j2-j1); nd+=n
        for k in range(n):
            x=a[i1+k] if i1+k<i2 else ""; y=b[j1+k] if j1+k<j2 else ""
            if x and y and op=="replace" and shape(x)==shape(y): regonly+=1
            out.append(f"{(i1+k)*4 if i1+k<i2 else 0:4x}* {x:<34} {y}")
if diff_only: out=trycc.context_lines(out,lambda l: l[4:5]=="*")
print("\n".join(out))
print(f"summary: {bad} word(s) differing after relocation handling (trycc's count)"
      f" ; size in words: retail {len(a)}, built {len(b)}"
      f" ; {nd} aligned line(s) differ, {regonly} of them register-only"
      + (f" ; {len(wrong)} relocation(s) to the wrong address" if wrong else "")
      + (f" ; {len(unchecked)} relocated word(s) unchecked (no address for {', '.join(sorted(set(unchecked)))})" if unchecked else ""))
