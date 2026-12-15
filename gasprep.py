#!/usr/bin/env python3
"""Prepare the compiler's assembly for gas itself, for a unit not assembled
through maspsx.

    cc1 ... | tools/gasprep.py | mipsel-linux-gnu-as -O2 ...

Most of a PlayStation game goes through maspsx, which stands in for Sony's
ASPSX: it leaves an instruction where the compiler put it and only adds the
nop after a branch. Some objects (Sony's own libraries from Psy-Q 4.3 on, as
linked into Ace Combat 3) were assembled by an assembler that fills delay
slots as gas does at -O2: the instruction before a jump moves into its slot
unless something forbids it (the loaded register of a load just before
`jr`). Such a unit is given to gas directly, which also places the
load-delay nops and expands the macros (`lw $2,sym`, `li`, `div` with its
checks). A unit is assembled this way when the game's Makefile sets
`ASSEMBLER := gas` for it (tools/batch.py unit_assembler reads the line;
tools/trycc.py --as gas).

Two spellings differ between the gas of the period and today's: `move` was
`addu rd,rs,$0`, and is `or rd,rs,$0` now; and the read-only section the
compiler asks for with `.rdata` (or `.section .rdata`) is `.rodata` in the
objects the build links (and in the split data), where today's gas would make
a section of another name. This filter writes each `move` as the `addu` and
`.rdata` as `.section .rodata` (`.rodata` alone is not a directive), and
changes nothing else.
"""
import re
import sys

MOVE = re.compile(r"^(\s*)move(\s+)(\$\w+),(\$\w+)\s*$")
RDATA = re.compile(r"^(\s*)(?:\.section\s+)?\.rdata\b")


def prepare(text):
    """cc1's assembly with every `move rd,rs` written as `addu rd,rs,$0` and
    `.rdata` as `.rodata`."""
    out = []
    for line in text.splitlines(keepends=True):
        r = RDATA.match(line)
        if r:
            line = RDATA.sub(lambda m: m.group(1) + ".section .rodata", line, count=1)
        m = MOVE.match(line.rstrip("\n"))
        if m:
            line = f"{m.group(1)}addu{m.group(2)}{m.group(3)},{m.group(4)},$0\n"
        out.append(line)
    return "".join(out)


def main():
    sys.stdout.write(prepare(sys.stdin.read()))


if __name__ == "__main__":
    main()
