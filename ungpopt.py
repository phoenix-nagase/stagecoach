#!/usr/bin/env python3
"""Undo the compiler's deferral of function bodies under a non-zero -G.

With a small-data threshold above zero and optimisation on, GCC 2.7.2's MIPS
port forces its global-pointer optimisation on (override_options in
config/mips/mips.c does this after option parsing, so -mno-gpopt cannot turn it
off) and then writes every function's text to a temporary file, appending that
file to the end of the output. Everything else — data, and every top-level
__asm__ block — goes to the output in source order. The intent was to get all
.extern size declarations ahead of the code for the system assembler; the
compiler's own comment notes it is unnecessary with GNU as.

For a unit that is entirely C this only reorders assembly text, and the object
comes out the same. For a unit that still includes assembly stubs it moves
every converted function to after all of the stubs, which displaces everything.

The read-only data needs care: literals and constants go to the main stream
as each function is compiled, and a jump table is part of its deferred body,
so in the original object a unit's tables come after all its other read-only
data. Putting a body back puts its table before the literals of later
functions, so the main stream's own .rdata is moved to the top, in order. The
tables stay with their bodies, which keeps them in function order among the
tables that assembly stubs bring with them.

The compiler leaves a marker where each function belonged: the `.align 2` it
emits before switching streams, followed by `.globl name` if the function is
global. This puts each deferred body back after its marker, in order, and moves
the `.extern` declarations to the top so they still precede every use.

It also writes cc1's switch for `__attribute__((section(".data")))`,
`.section .data,"aw",@progbits`, as `.data`, the same section: maspsx's
small-data scan ends a `.sdata` run at `.data` but stops with an error at
the long form, which follows a `.sdata` run when the object before it had
short literals. A section attribute that names a cleared section
(`.bss`, `.sbss`, on a definition built with -fno-common) gets the same long
form, `@progbits` and all, which gas warns about and, for `.sbss`, obeys:
those are written `.section .bss` and `.section .sbss`, as maspsx writes its
own.

    tools/ungpopt.py in.s out.s

It refuses rather than guesses: if the markers and the bodies do not pair up
one-to-one and by name, it exits with an error.
"""
import re
import sys


def compiler_rdata(s):
    """The compiler's own switch to read-only data. It writes `#NO_APP` only
    before the next instruction, so a constant it outputs right after a
    top-level __asm__ (a local array's initialiser in the function after an
    assembly stub) follows the stub with no `#NO_APP` between. The stubs'
    own read-only data is `.section .rodata`, never `.rdata`."""
    return re.match(r"\.rdata\b", s) is not None


def include_rodata(lines, i):
    """Whether lines[i] starts the text of an INCLUDE_RODATA (include_asm.h):
    `.section .rodata`, `.include "..."`, `.section .text`."""
    three = [x.strip() for x in lines[i:i + 3]]
    return len(three) == 3 and re.match(r"\.section\s+\.rodata$", three[0]) is not None \
        and three[1].startswith(".include") and re.match(r"\.section\s+\.text$", three[2]) is not None


def plain_data_switch(lines):
    """`.section .data,"aw",@progbits` written as `.data`, and the cleared
    sections' long forms as `.section .bss`, `.section .sbss` (see above)."""
    out = []
    for l in lines:
        m = re.match(r'\s*\.section\s+\.(data|bss|sbss),"aw",@progbits\s*$', l)
        if m:
            l = "\t.data\n" if m.group(1) == "data" else "\t.section .%s\n" % m.group(1)
        out.append(l)
    return out


def main():
    if sys.argv[1:] in (["-h"], ["--help"]):
        print(__doc__)
        return 0
    if len(sys.argv) != 3:
        sys.exit("usage: ungpopt.py in.s out.s")
    lines = plain_data_switch(open(sys.argv[1]).read().splitlines(keepends=True))

    ent = [i for i, l in enumerate(lines) if re.match(r"\s*\.ent\s", l)]
    if not ent:
        open(sys.argv[2], "w").writelines(lines)      # no functions at all
        return 0

    # The appended text starts after the main stream's last line: the run of
    # .extern declarations and .text directives the compiler writes just
    # before it copies the deferred text in.
    tail = ent[0]
    while tail > 0 and re.match(r"\s*(\.text|\.extern\s.*)?\s*$", lines[tail - 1]):
        tail -= 1
    main_part, tail_part = lines[:tail], lines[tail:]
    externs = [l for l in tail_part if re.match(r"\s*\.extern\s", l)]

    # Function bodies, in order: each runs to its `.end name`.
    bodies, cur = [], []
    for l in tail_part:
        if re.match(r"\s*\.extern\s", l):
            continue
        cur.append(l)
        m = re.match(r"\s*\.end\s+(\S+)", l)
        if m:
            name = re.search(r"\.ent\s+(\S+)", "".join(cur))
            bodies.append((name.group(1) if name else None, cur))
            cur = []
    if cur and any(x.strip() and x.strip() != ".text" for x in cur):
        sys.exit("ungpopt: text after the last function body")

    # Markers: `.align 2` written while the compiler believes it is in .text,
    # outside any #APP block. Data written in between switches its section
    # away from .text, so its own alignment is not mistaken for a marker.
    markers, in_app, section = [], False, "text"
    for i, l in enumerate(main_part):
        s = l.strip()
        if s == "#APP":
            in_app = True
            continue
        if s == "#NO_APP" or (in_app and compiler_rdata(s)):
            in_app = False
            if s == "#NO_APP":
                continue
        if in_app:
            continue
        m = re.match(r"\.(text|data|rdata|sdata|bss|sbss)\b", s)
        if m:
            section = m.group(1)
        elif s.startswith(".section"):
            section = "other"
        elif re.match(r"\.align\s+2$", s) and section == "text":
            nxt = main_part[i + 1].strip() if i + 1 < len(main_part) else ""
            g = re.match(r"\.globl\s+(\S+)", nxt)
            markers.append((i + 1 if g else i, g.group(1) if g else None))

    if len(markers) != len(bodies):
        sys.exit(f"ungpopt: {len(markers)} markers but {len(bodies)} deferred "
                 f"bodies in {sys.argv[1]}")
    for (pos, gname), (bname, _) in zip(markers, bodies):
        if gname is not None and gname != bname:
            sys.exit(f"ungpopt: marker for {gname} paired with body of {bname}")
    insert_at = {pos: body for (pos, _), (_, body) in zip(markers, bodies)}

    # The main stream's own read-only data (literals, constants), which the
    # compiler wrote ahead of every deferred body and so ahead of every jump
    # table: it goes to the top, in order.
    # INCLUDE_RODATA's three lines in an #APP block (a constant that a
    # function still in assembly uses) are main-stream read-only data too,
    # and go with it in order.
    hoisted, keep, in_app, in_rdata = [], [True] * len(main_part), False, False
    for i, l in enumerate(main_part):
        s = l.strip()
        if s == "#APP":
            in_app, in_rdata = True, False
        elif s == "#NO_APP":
            in_app = False
        if in_app and compiler_rdata(s):
            in_app = False
        if in_app and include_rodata(main_part, i) and i not in insert_at:
            for k in range(i, i + 3):
                hoisted.append(main_part[k])
                keep[k] = False
            continue
        if not in_app and s not in ("#APP", "#NO_APP"):
            if re.match(r"\.rdata\b", s):
                in_rdata = True
            elif re.match(r"\.(text|data|sdata|bss|sbss|section)\b", s):
                in_rdata = False
            if in_rdata and i not in insert_at:
                hoisted.append(l)
                keep[i] = False

    if any(include_rodata(main_part, i) and not keep[i] for i in range(len(main_part))):
        # The included assembly uses the macros of include_asm.h's first
        # block (`.include "include/macro.inc"`): they go first.
        for i, l in enumerate(main_part):
            if keep[i] and re.match(r'\s*\.include\s+"include/[^"]*\.inc"', l):
                hoisted.insert(0, l)
                keep[i] = False
                break
    out = []
    for i, l in enumerate(main_part):
        if keep[i]:
            out.append(l)
        if i == 0:
            out.extend(externs)          # ahead of every use
            if hoisted:
                out.extend(hoisted)
                out.append("\t.text\n")
        if i in insert_at:
            out.extend(insert_at[i])
    open(sys.argv[2], "w").writelines(out)
    return 0


if __name__ == "__main__":
    import _venv
    _venv.reexec()
    sys.exit(main())
