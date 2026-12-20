#!/usr/bin/env python3
"""The data entries of ACE2.DAT as packs: parts, and what each part holds.

Written for Ace Combat 2 (Bellissima): the format of ACE2.DAT; adapt it for
another game.

    tools/analysis/entries.py [region dir] [first [last]]

A pack is a count and that many offsets. In entries 2-29 and 54-178 the count
is preceded by the entry's size in bytes and the offsets are from the start
of the entry; inside a part, and in entries 179-225, they are from the count.
A part that is itself a pack of TIM images is reported as such, with where
each image goes in VRAM when -v is given. The last line counts `jr $ra` words in the entries listed:
none means no MIPS code (docs/disc.md, "The data entries").
"""
import os
import struct
import sys

if __name__ == "__main__" and sys.argv[1:] in (["-h"], ["--help"]):
    print(__doc__)
    sys.exit(0)

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import project  # noqa: E402

# ACE2.DAT's reader is the game's extract hook (stagecoach.toml).
Archive = project.load().hook("extract_hook").Archive


def u32(d, o):
    return struct.unpack_from("<I", d, o)[0]


def pack(d, lo, hi):
    """Offsets of a pack at d[lo:hi], or None if it is not one."""
    if hi - lo < 8:
        return None
    n = u32(d, lo)
    if not 0 < n < 512 or lo + 4 + 4 * n > hi:
        return None
    offs = [u32(d, lo + 4 + 4 * i) for i in range(n)]
    if min(offs) < 4 + 4 * n or max(offs) > hi - lo:  # items may repeat
        return None
    return offs


def tim(d, o):
    """VRAM placement of the TIM at d[o:], or None."""
    if o + 20 > len(d) or u32(d, o) != 0x10:
        return None
    flags, p, out = u32(d, o + 4), o + 8, []
    for name in (("clut",) if flags & 8 else ()) + ("image",):
        x, y, w, h = struct.unpack_from("<4H", d, p + 4)
        out.append(f"{name} ({x},{y}) {w}x{h}")
        p += u32(d, p)
    return ", ".join(out)


def describe(d, lo, hi, verbose):
    offs = pack(d, lo, hi)
    if offs is None:
        return "data " + d[lo:lo + 16].hex()
    tims = [tim(d, lo + o) for o in offs]
    if lo + offs[0] + 8 > hi:
        return f"pack of {len(offs)}, all empty"
    if all(tims):
        s = f"pack of {len(offs)} TIM"
        if verbose:
            s += "".join(f"\n        +0x{o:X} {t}" for o, t in zip(offs, tims))
        return s
    return f"pack of {len(offs)}, first item " + d[lo + offs[0]:lo + offs[0] + 8].hex()


def main(argv):
    verbose = "-v" in argv
    argv = [a for a in argv if a != "-v"]
    region = argv[0] if argv and not argv[0].isdigit() else "disc/usa"
    nums = [int(a) for a in argv if a.isdigit()]
    arch = Archive(os.path.join(region, "ACE2.DAT"))
    first = nums[0] if nums else 2
    last = nums[1] if len(nums) > 1 else (nums[0] if nums else len(arch.entries) - 1)
    jr = 0
    for e in arch.entries[first:last + 1]:
        d = arch.data(e)
        jr += sum(1 for (w,) in struct.iter_unpack("<I", d[:len(d) & ~3]) if w == 0x03E00008)
        sized = u32(d, 0) == e.size
        offs = pack(d, 4 if sized else 0, e.size)
        if offs is None:
            print(f"entry {e.index}: 0x{e.size:X} bytes, not a pack: {d[:16].hex()}")
            continue
        print(f"entry {e.index}: 0x{e.size:X} bytes, {len(offs)} parts"
              + ("" if sized else " (no size word)"))
        for i, o in enumerate(offs):
            end = offs[i + 1] if i + 1 < len(offs) else e.size
            print(f"    part {i} +0x{o:X} 0x{end - o:X}: {describe(d, o, end, verbose)}")
    print(f"jr $ra words in entries {first}-{last}: {jr}")


if __name__ == "__main__":
    main(sys.argv[1:])
