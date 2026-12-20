#!/usr/bin/env python3
"""Name the BIOS call stubs from their vector and function number.

A PsyQ BIOS call is a hand-written three-instruction stub:

    addiu $t2, $zero, 0xA0      # or 0xB0, 0xC0: the vector
    jr    $t2
    addiu $t1, $zero, N         # the function number, in the delay slot

and the (vector, N) pair is the function. This finds every split function of
exactly that shape (12 bytes) and prints a `tools/rename.py --table` line for
each one the table below names, as the PsyQ 3.7 library objects name them
(tools/analysis/psyqsig.py agrees on every stub it covers). The pad and card
stubs are InitPAD2, StartCARD2 and so on: InitPAD, StartPAD, StopPAD and
PAD_init are C wrappers in libapi's PAD.OBJ that call them. firstfile is the
BIOS's firstfile2. `exit` is one of the names GCC knows (see NAMES below). Stubs splat merged with the function after them (no boundary
there yet) and pairs the table leaves out are listed as comments.

    tools/analysis/biosnames.py [program ...] > bios.txt
    tools/rename.py --table bios.txt --no-twins --split

Needs `make split` to have run. The table is the BIOS's, not the game's: it
carries to any PsyQ game.
"""
import glob
import os
import re
import sys

if __name__ == "__main__" and sys.argv[1:] in (["-h"], ["--help"]):
    print(__doc__)
    sys.exit(0)

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import project  # noqa: E402

P = project.load()

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# (vector, function) -> PsyQ name. Numbers from the BIOS function summary
# (psx-spx, "Kernel (BIOS)"); names as the PsyQ library objects have them.
NAMES = {
    (0xA0, 0x39): "InitHeap",
    (0xA0, 0x43): "Exec",
    (0xA0, 0x44): "FlushCache",
    (0xA0, 0x49): "GPU_cw",
    (0xA0, 0x70): "_bu_init",
    (0xA0, 0x72): "_96_remove",
    (0xA0, 0xA1): "SystemError",
    (0xA0, 0xAB): "_card_info",
    (0xA0, 0xAC): "_card_load",
    (0xB0, 0x07): "DeliverEvent",
    (0xB0, 0x08): "OpenEvent",
    (0xB0, 0x09): "CloseEvent",
    (0xB0, 0x0B): "TestEvent",
    (0xB0, 0x0C): "EnableEvent",
    (0xB0, 0x0D): "DisableEvent",
    (0xB0, 0x10): "ChangeTh",
    (0xB0, 0x12): "InitPAD2",
    (0xB0, 0x13): "StartPAD2",
    (0xB0, 0x14): "StopPAD2",
    (0xB0, 0x15): "PAD_init2",
    (0xB0, 0x16): "PAD_dr",
    (0xB0, 0x17): "ReturnFromException",
    (0xB0, 0x18): "ResetEntryInt",
    (0xB0, 0x19): "HookEntryInt",
    (0xB0, 0x32): "open",
    (0xB0, 0x34): "read",
    (0xB0, 0x35): "write",
    (0xB0, 0x36): "close",
    (0xB0, 0x41): "format",
    (0xB0, 0x42): "firstfile",
    (0xB0, 0x43): "nextfile",
    (0xB0, 0x4A): "InitCARD2",
    (0xB0, 0x4B): "StartCARD2",
    (0xB0, 0x4C): "StopCARD2",
    (0xB0, 0x4E): "_card_write",
    (0xB0, 0x50): "_new_card",
    (0xB0, 0x51): "Krom2RawAdd",
    (0xB0, 0x5B): "ChangeClearPAD",
    (0xC0, 0x02): "SysEnqIntRP",
    (0xC0, 0x03): "SysDeqIntRP",
    (0xC0, 0x0A): "ChangeClearRCnt",
}
# B0:38 is the BIOS exit(). GCC 2.7.2 declares `exit` itself, as a function
# that does not return; the callers here already declared the stub noreturn,
# and the build stayed byte-identical with the name. In another game, check.
NAMES[(0xB0, 0x38)] = "exit"
HELD = {}

SHAPE = re.compile(
    r"addiu \$t2, \$zero, (0x[ABC]0)\n"
    r"jr \$t2\n"
    r"addiu \$t1, \$zero, (0x[0-9A-F]+|\d+)$")


def stubs(program, region=P.reference):
    """[(address, name, vector, number, exact)] of every function that starts
    with a stub; exact when the function is the stub alone."""
    out = []
    for path in glob.glob(os.path.join(REPO, "asm", region, program, "nonmatchings",
                                       "*", "*.s")):
        text = open(path).read()
        m = re.search(r"^nonmatching (\S+), (0x[0-9A-Fa-f]+)", text, re.M)
        if not m:
            continue
        rows = re.findall(r"/\* \w+ ([0-9A-F]{8}) [0-9A-F]{8} \*/\s+(\S.*)", text)
        if len(rows) < 3:
            continue
        ins = "\n".join(re.sub(r"\s+", " ", r[1]).strip() for r in rows[:3])
        s = SHAPE.fullmatch(ins)
        if not s:
            continue
        out.append((int(rows[0][0], 16), m.group(1), int(s.group(1), 16),
                    int(s.group(2), 0), int(m.group(2), 16) == 12))
    return sorted(out)


def main():
    programs = sys.argv[1:] or list(P.program_names())
    for p in programs:
        print(f"# {p}")
        seen = {}
        for addr, name, vec, n, exact in stubs(p):
            key = (vec, n)
            new = NAMES.get(key)
            tag = f"{vec:02X}:{n:02X}"
            if not exact:
                print(f"# {p} {name} {tag} {new or '?'}: merged with the function "
                      f"after it (no boundary pinned); not named")
            elif new is None:
                print(f"# {p} {name} {tag}: {HELD.get(key, 'not in the table')}")
            elif new in seen:
                print(f"# {p} {name} {tag}: a second {new} stub (first {seen[new]})")
            elif name != new:
                seen[new] = name
                print(f"{p} {name} {new}")


if __name__ == "__main__":
    main()
