#!/usr/bin/env python3
"""Side-by-side disassembly of retail and a candidate, aligned by difflib.

    tools/asmdiff.py cand.c <addr> <size> [G; default the unit's] [program; default: the one whose image holds addr, as trycc's] [--warnings] [--diff]
                     [--region eur]   (another release's image and symbols)
                     [-p program]     (the program, as trycc's -p, instead of the 5th word)
    tools/asmdiff.py cand.c $(tools/showfn.sh --args <function>)      (address, size and -p)

--march ARCH overrides the assembler architecture. Repeat --cc1-flag=-f...
to append individual compiler options.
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
The compiler, its cpp defines, the cc1 and maspsx flags, the -G and the
assembler are trycc's: the project file's (`[build] compiler`, cc1_flags,
maspsx_flags) unless the Makefile gives the unit that holds the address its own
(`COMPILER :=`, `CC1FLAGS +=`, `ASSEMBLER := gas`, its -G); --gcc <version> and
--as maspsx|gas override. Without that a call or jump of a unit assembled by gas
(delay slots filled) would be marked "reloc: wrong address" for sitting at
another offset than retail's, though `make` matches it.
"""
import argparse
import sys, os, struct, subprocess, tempfile, difflib, re
REPO=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO+"/tools")
import _venv
_venv.reexec()
import trycc
if "--help" in sys.argv or "-h" in sys.argv:
    print(__doc__)
    sys.exit(0)
probe = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
trycc.add_probe_flags(probe)
options, argv = probe.parse_known_args(sys.argv[:])
diff_only = "--diff" in argv
if diff_only:
    argv.remove("--diff")
region = trycc.REF
if "--region" in argv:
    i = argv.index("--region")
    if i + 1 >= len(argv):
        sys.exit("--region takes a value")
    region = argv[i + 1]; del argv[i:i + 2]
prog_opt = None
if "-p" in argv:
    i = argv.index("-p")
    if i + 1 >= len(argv) or argv[i + 1] not in trycc.PROGRAMS:
        sys.exit("-p takes one of " + " ".join(trycc.PROGRAMS))
    prog_opt = argv[i + 1]; del argv[i:i + 2]
overrides = {}
for flag in ("--gcc", "--as"):
    if flag in argv:
        i = argv.index(flag)
        if i + 1 >= len(argv):
            sys.exit(f"{flag} takes a value")
        overrides[flag] = argv[i + 1]; del argv[i:i + 2]
if "--warnings" in argv:
    argv.remove("--warnings"); trycc.SHOW_WARNINGS = True
if not 4 <= len(argv) <= 6:
    sys.exit(__doc__)
src, addr, size = argv[1], int(argv[2],0), int(argv[3],0)
G = argv[4] if len(argv)>4 else None
try:
    prog = prog_opt or (argv[5] if len(argv)>5 else trycc.program_at(addr))
except ValueError as e:
    sys.exit(str(e))
if prog not in trycc.PROGRAMS:
    sys.exit(f"unknown program {prog}")
if overrides.get("--as", "gas") not in ("maspsx", "gas"):
    sys.exit("--as takes maspsx or gas")
if G is None:
    G = str(trycc.default_g(prog, addr, region))   # the unit's, as trycc's
# The unit's compiler, cc1 options and assembler, as the Makefile builds it
# (trycc's defaults; --gcc and --as override): a unit assembled by gas itself
# fills delay slots, so its calls and jumps sit at other offsets than maspsx's.
compiler = "gcc-" + overrides.get("--gcc", trycc.default_compiler(prog, addr, region)).removeprefix("gcc-")
assembler = overrides.get("--as", trycc.default_assembler(prog, addr, region))
toolchain = trycc.P.toolchain(compiler)
if not os.path.exists(os.path.join(toolchain, "cc1")):
    sys.exit(f"no {os.path.relpath(toolchain, REPO)}/cc1; run tools/get_toolchain.sh {compiler[len('gcc-'):]}")
CROSS=trycc.CROSS
want=trycc.retail_bytes(prog,region,addr,size)
def dis(b, tmp, name, wrong=()):
    """Normalised instructions: branch targets masked, j/jal keep their target
    (so calls to different functions are different lines), a word relocated to
    the wrong address marked."""
    p=os.path.join(tmp,name); open(p,"wb").write(b)
    out=subprocess.run([CROSS+"objdump","-D","-z","-b","binary","-mmips:3000","-EL","-M","gpr-names=32",p],stdout=subprocess.PIPE,text=True,check=True).stdout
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
trycc.host_check(src, region)
with tempfile.TemporaryDirectory() as tmp:
    j=lambda n: os.path.join(tmp,n)
    trycc.run([os.path.join(toolchain,"cpp")]+list(trycc.project.cpp_flags(compiler))+list(trycc.project.implied_defines(compiler))+[trycc.region_def(region),"-I"+os.path.join(REPO,trycc.P.include_root),src,j("t.i")])
    trycc.run(trycc.cc1_cmd(os.path.join(toolchain,"cc1"),G,extra=trycc.default_cc1_flags(prog, addr, region) + options.cc1_flag)+[j("t.i"),"-o",j("t.s")])
    trycc.assemble(j("t.s"), j("t.o"), G, assembler, bool(os.environ.get("EXPAND_DIV")),
                   gas_settings=trycc.probe_settings(prog, addr, region, assembler), march=options.march,
                   gp_extern=options.gp_extern)
    trycc.run([CROSS+"objcopy","-O","binary","--only-section=.text",j("t.o"),j("t.bin")])
    got=open(j("t.bin"),"rb").read()
    elf=trycc.linked_symbols(prog,region)
    resolved={}
    rel=trycc.check_relocs(j("t.o"),want,got,addr,prog,trycc.program_symbols(prog,region,elf),resolved,region=region)
    # The same word-by-word decision trycc.py makes.
    # Like trycc.py, count the alignment padding retail has after the function.
    nxt=trycc.next_function(addr,elf); pad=nxt-(addr+size) if nxt else 0
    full=want
    if 0<pad<=64: full=trycc.retail_bytes(prog,region,addr,size+pad)
    rows,bad,wrongn,checked,unchecked=trycc.compare_words(full,got,rel)
    g=bytearray(got); wrong=set()
    for off,w,gw,kind,status,detail in rows:
        if status=="wrong": wrong.add(off//4)
        if status in ("wrong","diff") and off in resolved:
            g[off:off+4]=struct.pack("<I",resolved[off])
        elif status in ("reloc","unchecked"):
            g[off:off+4]=w        # resolves to retail's word, or has no address: not a difference
    got=bytes(g)
    a=dis(full,tmp,"w"); b=dis(got,tmp,"g",wrong)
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
