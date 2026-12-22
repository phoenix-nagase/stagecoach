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

One spelling differs between the gas of the period and today's: `move` was
`addu rd,rs,$0`, and is `or rd,rs,$0` now. This filter writes each `move` as
the `addu` by default. With --binutils-2.8-div it also expands register division
with the checks emitted by binutils 2.8.1. (`.rdata` stays `.rdata`: the linker
script places it, and renaming it moves the data.)
"""
import argparse
import re
import sys

MOVE = re.compile(r"^(\s*)move(\s+)(\$\w+),(\$\w+)\s*$")


# Only three-register pseudo-instructions from cc1. A zero destination
# encodes the actual instruction. The overflow check requires a free $at.
DIV = re.compile(r"^\s*(div|rem)(u?)\s+\$(\d+),\s*\$(\d+),\s*\$(\d+)\s*(?:#.*)?$")


def expand_div(m, index):
    op, unsigned, dst, lhs, rhs = m.groups()
    if any(not 2 <= int(reg) <= 31 for reg in (dst, lhs, rhs)):
        return m.string
    valid = f".Lgasprep_div_{index}"
    done = valid + "_done"
    # Leave the real divide in reorder mode so gas handles load delay
    # and the two-instruction gap after a preceding mflo or mfhi.
    lines = [f"div{unsigned} $0,${lhs},${rhs}",
             ".set push", ".set noreorder", ".set noat",
             f"bnez ${rhs},{valid}", "nop", "break 7", valid + ":"]
    if not unsigned:
        lines += ["addiu $1,$0,-1", f"bne ${rhs},$1,{done}",
                  "lui $1,0x8000", f"bne ${lhs},$1,{done}",
                  "nop", "break 6", done + ":"]
    read = "mflo" if op == "div" else "mfhi"
    lines += [".set pop", f"{read} ${dst}"]
    return "".join("\t" + line + "\n" for line in lines)


def prepare(text, flags=()):
    """Apply the same gas preparation options in make and standalone probes."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binutils-2.8-div", dest="legacy_div", action="store_true",
                        help="emit binutils 2.8.1 register division checks")
    args = parser.parse_args(flags)
    out = []
    inline = False
    for index, line in enumerate(text.splitlines(keepends=True)):
        if line.strip() in ("#APP", "#NO_APP"):
            inline = line.strip() == "#APP"
        m = MOVE.match(line.rstrip("\n"))
        if m:
            line = f"{m.group(1)}addu{m.group(2)}{m.group(3)},{m.group(4)},$0\n"
        elif args.legacy_div and not inline and (div := DIV.fullmatch(line)):
            line = expand_div(div, index)
        out.append(line)
    return "".join(out)


def main():
    if sys.argv[1:] in (["-h"], ["--help"]):
        prepare("", sys.argv[1:])
    sys.stdout.write(prepare(sys.stdin.read(), sys.argv[1:]))


if __name__ == "__main__":
    main()
