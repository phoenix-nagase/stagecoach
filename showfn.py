#!/usr/bin/env python3
"""A function's assembly, compactly: one instruction per line with its address.

    tools/showfn.sh <function>                    find the unit itself
    tools/showfn.sh -p <program> <function>       only look in that program
    tools/showfn.sh [program/]<unit> <function>   as before: 3610 func_801CB834,
                                                  <program>/<unit> <function>
    tools/showfn.sh --size <function>             just the header line
    tools/showfn.sh --args <function>             just `0x<addr> 0x<size> -p <prog>`,
                                                  to put after a candidate's name:
        tools/trycc.py cand.c $(tools/showfn.sh --args func_801CB834)

The first line is a header `# 0x<addr> 0x<size> <prog>/<unit>`: the address and
size tools/trycc.py and tools/asmdiff.py take (and -p <prog>), the program and
the unit. For a function still in asm/<reference>/<prog>/nonmatchings it is the split
assembly and the size from its `nonmatching` line. A function already matched
(or not split out) is disassembled from the built program, build/<reference>/<prog>.elf,
over the symbol's address range (its size, or up to the next symbol), so a
sibling's retail code can be read: branch targets show as addresses, immediates
in decimal, and calls as `jal <addr> <name>` instead of the split syntax. The
ELF is only as old as the last `make`. --args prints the header's address and
size and the program as options, with no `#` and no unit, so the line can be
passed on as it is to tools/trycc.py and tools/asmdiff.py (both take -p).
"""
import glob, os, re, subprocess, sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import project  # noqa: E402

if __name__ == "__main__" and ("--help" in sys.argv or "-h" in sys.argv):
    print(__doc__.strip())
    sys.exit(0)

P = project.load()
REF = P.reference
PROGS = P.program_names()
CROSS = "mipsel-linux-gnu-"
REGS = r"\b(zero|at|v[01]|a[0-3]|t[0-9]|s[0-8]|k[01]|gp|sp|fp|ra)\b"


def die(msg):
    sys.exit(f"showfn: {msg}")


def split_asm(prog, unit, func):
    f = f"{REPO}/asm/{REF}/{prog}/nonmatchings/{unit}/{func}.s"
    return f if os.path.isfile(f) else None


def split_header(lines, func):
    """(first address, size) of func's own text in a split asm file. The file
    of a function with a jump table starts with a .rodata block (its own
    `nonmatching jtbl_...` line and the table's words): those are not the
    function, so only the part from `glabel <func>` on is used."""
    start = next((k for k, l in enumerate(lines)
                  if re.match(rf"glabel {re.escape(func)}\s*$", l)), 0)
    m = next((re.match(rf"nonmatching {re.escape(func)}, (0x[0-9A-Fa-f]+)", l)
              for l in lines if re.match(rf"nonmatching {re.escape(func)},", l)), None)
    ins = [re.match(r"\s*/\* [0-9A-F]+ ([0-9A-F]{8}) [0-9A-F]{8} \*/", l)
           for l in lines[start:]]
    ins = [i for i in ins if i]
    if not ins:
        return None
    return ins[0].group(1), (int(m.group(1), 16) if m else 4 * len(ins))


ARGS = False        # --args: the header is `0x<addr> 0x<size> -p <prog>`, for $(...)


def header(addr, size, prog, unit):
    """The first line: `# 0x<addr> 0x<size> <prog>/<unit>`, or with --args
    the words tools/trycc.py and tools/asmdiff.py take after the candidate."""
    if ARGS:
        return f"{addr} 0x{size:X} -p {prog}"
    return f"# {addr} 0x{size:X} {prog}/{unit}"


def show_split(f, prog, unit, func, size_only):
    lines = open(f).read().splitlines()
    body = []
    for l in lines:
        if not l.strip() or l.startswith(("glabel", "endlabel", "nonmatching")):
            continue
        body.append(re.sub(r" +", " ", re.sub(
            r"/\* [0-9A-F]+ ([0-9A-F]{8}) [0-9A-F]{8} \*/ +", r"\1 ", l)).strip())
    head = split_header(lines, func)
    if not head:
        die(f"{func}: no instructions in {os.path.relpath(f, REPO)}")
    print(header("0x" + head[0], head[1], prog, unit))
    if not size_only:
        print("\n".join(body))


def elf_symbols(prog):
    elf = f"{REPO}/build/{REF}/{prog}.elf"
    if not os.path.exists(elf):
        return []
    out = subprocess.check_output([CROSS + "nm", "-S", "-n", elf], text=True)
    syms = []
    for l in out.splitlines():
        p = l.split()
        if len(p) == 4 and p[2] in "Tt":
            syms.append((int(p[0], 16), int(p[1], 16), p[3]))
        elif len(p) == 3 and p[1] in "Tt":
            syms.append((int(p[0], 16), 0, p[2]))
    return syms


def unit_of(prog, func):
    """The unit whose object defines func (build/<reference>/src), or '?'."""
    pat = f"{REPO}/build/{REF}/{P.program(prog).sources}/*.c.o"
    for o in sorted(glob.glob(pat)):
        out = subprocess.run([CROSS + "nm", "--defined-only", o], capture_output=True,
                             text=True).stdout
        if re.search(rf"\s[Tt] {re.escape(func)}$", out, re.M):
            return os.path.basename(o)[:-4].rsplit(".", 1)[0]
    return "?"


def show_built(prog, func, size_only):
    syms = elf_symbols(prog)
    for k, (a, sz, name) in enumerate(syms):
        if name == func:
            if not sz:
                nxt = next((b for b, _, _ in syms[k + 1:] if b > a), None)
                if nxt is None:
                    die(f"{func}: no size and no following symbol in {prog}.elf")
                sz = nxt - a
            break
    else:
        return False
    print(header(f"0x{a:08X}", sz, prog, "" if ARGS else unit_of(prog, func)))
    if size_only:
        return True
    out = subprocess.run([CROSS + "objdump", "-d", "-z", "--no-show-raw-insn",
                          f"--start-address=0x{a:x}", f"--stop-address=0x{a + sz:x}",
                          f"{REPO}/build/{REF}/{prog}.elf"], stdout=subprocess.PIPE,
                         text=True, check=True).stdout
    for l in out.splitlines():
        m = re.match(r"\s*([0-9a-f]+):\t(\S+)(?:\t(.*))?$", l)
        if m:
            ops = re.sub(REGS, r"$\1", m.group(3) or "")
            print(f"{int(m.group(1), 16):08X} {m.group(2)} {ops}".rstrip())
    return True


def main():
    main_with(sys.argv[1:])


def main_with(a):
    global ARGS
    ARGS = "--args" in a
    size_only = "--size" in a or ARGS
    a = [x for x in a if x not in ("--size", "--args")]
    prog = None
    if "-p" in a:
        k = a.index("-p")
        if k + 1 >= len(a) or a[k + 1] not in PROGS:
            die("-p takes one of " + " ".join(PROGS))
        prog = a[k + 1]
        del a[k:k + 2]
    if not a or len(a) > 2:
        sys.exit(__doc__)
    unit = None
    if len(a) == 2:
        if "/" in a[0]:
            prog, unit = a[0].split("/", 1)
        else:
            prog, unit = prog or P.boot.name, a[0]
    func = a[-1]
    if unit:
        f = split_asm(prog, unit, func)
        if f:
            return show_split(f, prog, unit, func, size_only)
        if not show_built(prog, func, size_only):
            die(f"no assembly for {func} in unit {prog}/{unit}, and no symbol in build/{REF}/{prog}.elf")
        return
    found = []
    for p in ([prog] if prog else PROGS):
        for f in glob.glob(f"{REPO}/asm/{REF}/{p}/nonmatchings/*/{func}.s"):
            found.append((p, f.split("/")[-2], f))
    if len(found) > 1:
        die(f"{func} is in several units ({', '.join(p + '/' + u for p, u, _ in found)}); "
            "give -p <prog> or <prog>/<unit>")
    if found:
        p, u, f = found[0]
        return show_split(f, p, u, func, size_only)
    hits = [p for p in ([prog] if prog else PROGS)
            if any(n == func for _, _, n in elf_symbols(p))]
    if len(hits) != 1:
        die(f"{func}: " + ("not in any program's nonmatchings or built ELF"
            if not hits else f"in several programs ({' '.join(hits)}); give -p <prog>")
            + ("" if os.path.exists(f"{REPO}/build/{REF}/{P.boot.name}.elf")
               else f" (no build/{REF}/*.elf: run make)"))
    show_built(hits[0], func, size_only)


if __name__ == "__main__":
    import _venv
    _venv.reexec()
    import signal
    signal.signal(signal.SIGPIPE, signal.SIG_DFL)  # quiet under "| head"
    main()
