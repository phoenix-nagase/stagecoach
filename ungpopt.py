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

The compiler leaves a marker where each function belonged: the `.align 2` it
emits before switching streams, followed by `.globl name` if the function is
global. This puts each deferred body back after its marker, in order, and moves
the `.extern` declarations to the top so they still precede every use.

    tools/ungpopt.py in.s out.s [plain-externs.txt [program/unit | src/path]]

It refuses rather than guesses: if the markers and the bodies do not pair up
one-to-one and by name, it exits with an error.

The optional list names small variables whose `.extern sym, size` line is
dropped, so the assembler reaches them with lui instead of $gp. ASPSX used
$gp only for small data it saw defined or common in the same file; a variable
defined with an initialiser in one unit and declared `extern` in the others was
reached with lui from those others. This project declares every global
`extern` and lets the `.extern` size decide, so the exceptions are listed. An
entry can be limited to one unit (`name @dat00/51B54`); the optional fourth
argument names the unit being compiled, as `dat00/51B54` or its source path
(tools/plainext.py has the format and the one reader every tool shares).
"""
import os
import re
import sys


def read_names(path, program=None, unit=None):
    """Symbol names from a list file that apply to the unit: the unscoped ones
    and those scoped to program/unit (plainext.names_for)."""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from plainext import names_for
    return names_for(program, unit, path=path)


def drop_externs(lines, names):
    """Remove `.extern name, size` lines for the given names."""
    if not names:
        return lines
    return [l for l in lines
            if not ((m := re.match(r"\s*\.extern\s+([^,\s]+)", l)) and m.group(1) in names)]


def main():
    if len(sys.argv) not in (3, 4, 5):
        sys.exit("usage: ungpopt.py in.s out.s [plain-externs.txt [program/unit]]")
    lines = open(sys.argv[1]).read().splitlines(keepends=True)
    if len(sys.argv) >= 4:
        program = unit = None
        if len(sys.argv) == 5:
            if re.fullmatch(r"(main|dat00|dat01)/\w+", sys.argv[4]):
                program, unit = sys.argv[4].split("/")
            else:
                from plainext import unit_of_path
                program, unit = unit_of_path(sys.argv[4])
        lines = drop_externs(lines, read_names(sys.argv[3], program, unit))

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
        if s == "#NO_APP":
            in_app = False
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

    out = []
    insert = {pos: body for (pos, _), (_, body) in zip(markers, bodies)}
    for i, l in enumerate(main_part):
        out.append(l)
        if i == 0:
            out.extend(externs)          # ahead of every use
        if i in insert:
            out.extend(insert[i])
    open(sys.argv[2], "w").writelines(out)
    return 0


if __name__ == "__main__":
    import _venv
    _venv.reexec()
    sys.exit(main())
