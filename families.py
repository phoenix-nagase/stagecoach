#!/usr/bin/env python3
"""Group functions by instruction shape, to find families worth batching.

Converting functions one at a time is slow. Many are near-duplicates that
differ only in a constant or a call target, and once one of those matches its
siblings follow immediately — which is also much better evidence about compiler
flags than any single function.

Two groupings are produced:

  exact    identical instruction-for-instruction once jump and branch targets
           are masked out. These are the same function compiled more than once,
           so one body serves all of them.

  shape    identical once immediates are masked too. These differ only in
           constants, like a family of initialisers writing different values,
           and can be written from one template.

    tools/families.py                 # families worth converting, largest first
    tools/families.py --show <addr>   # the differing immediates within a family
"""
import argparse
import collections
import glob
import os
import re
import struct
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import project  # noqa: E402

P = project.load()
BOOT = P.boot
LOAD_ADDR = BOOT.load

BOLD, DIM, GREEN, RESET = "\033[1m", "\033[2m", "\033[32m", "\033[0m"

# Opcodes whose low 26 bits are an absolute target.
JUMPS = {2, 3}
# Opcodes whose low 16 bits are a PC-relative offset.
BRANCHES = {1, 4, 5, 6, 7, 0x14, 0x15, 0x16, 0x17}
# Opcodes whose low 16 bits are an immediate or displacement.
IMMEDIATE = set(range(8, 16)) | set(range(0x20, 0x2F))


def normalise(word, mask_immediates):
    op = word >> 26
    if op in JUMPS:
        return word & 0xFC000000
    if op in BRANCHES:
        return word & 0xFFFF0000
    if mask_immediates and op in IMMEDIATE:
        return word & 0xFFFF0000
    return word


def load_functions(region):
    """Return [(addr, size, name, unit, converted)] for every known function."""
    out = []
    # The boot module's: the image read is main.text, and a real name (printf)
    # is in every program, so the other programs' C must not count.
    pattern = os.path.join(REPO, "asm", region, BOOT.name, "nonmatchings", "**", "*.s")
    converted = set()
    for path in glob.glob(os.path.join(REPO, BOOT.source_glob)):
        text = open(path).read()
        stubs = set(re.findall(r'INCLUDE_ASM\("[^"]+",\s*(\w+)\)', text))
        for name in re.findall(r"^\w[\w \*]*?(\w+)\(", text, re.M):
            if name not in stubs:
                converted.add(name)
    for path in glob.glob(pattern, recursive=True):
        text = open(path).read()
        m = re.search(r"^nonmatching (\S+), 0x([0-9A-Fa-f]+)", text, re.M)
        if not m:
            continue
        name, size = m.group(1), int(m.group(2), 16)
        unit = os.path.basename(os.path.dirname(path))
        # The address from the assembly, never parsed out of the name.
        addr = None
        code = text[text.index(".section .text"):] if ".section .text" in text else text
        mm = re.search(r"/\* \w+ ([0-9A-F]{8}) ", code)
        if mm:
            addr = int(mm.group(1), 16)
        if addr is not None:
            out.append((addr, size, name, unit, name in converted))
    return sorted(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--region", default=P.reference)
    ap.add_argument("--kind", choices=("exact", "shape", "both"), default="both")
    ap.add_argument("--min-members", type=int, default=2)
    ap.add_argument("--max-size", type=lambda s: int(s, 0), default=0x200)
    ap.add_argument("--show", help="address of a family member; list its immediates")
    args = ap.parse_args()

    target = os.path.join(REPO, "disc", args.region, BOOT.name + ".text")
    if not os.path.exists(target):
        sys.exit("no extracted image; run `make setup DISC=...` first")
    image = open(target, "rb").read()

    fns = load_functions(args.region)
    if not fns:
        sys.exit("no split assembly found; run `make split` first")

    def words(addr, size):
        off = addr - LOAD_ADDR
        if off < 0 or off + size > len(image):
            return None
        return [struct.unpack_from("<I", image, off + i * 4)[0]
                for i in range(size // 4)]

    groups = {"exact": collections.defaultdict(list),
              "shape": collections.defaultdict(list)}
    for addr, size, name, unit, done in fns:
        if size > args.max_size or size < 8:
            continue
        w = words(addr, size)
        if w is None:
            continue
        for kind, mask in (("exact", False), ("shape", True)):
            key = tuple(normalise(x, mask) for x in w)
            groups[kind][key].append((addr, size, name, unit, done))

    if args.show:
        want = int(args.show, 0)
        for key, members in groups["shape"].items():
            if not any(a == want for a, *_ in members):
                continue
            print(f"{BOLD}family of {len(members)}, "
                  f"{members[0][1]} bytes each{RESET}")
            for addr, size, name, unit, done in members:
                w = words(addr, size)
                imms = [f"0x{x & 0xFFFF:X}" for x in w
                        if (x >> 26) in IMMEDIATE]
                flag = f"{GREEN}done{RESET}" if done else "    "
                print(f"  0x{addr:08X} {name:<20} {unit:<6} {flag} "
                      f"{' '.join(imms)}")
            return 0
        sys.exit(f"no family contains 0x{want:08X}")

    for kind in (("exact", "shape") if args.kind == "both" else (args.kind,)):
        rows = []
        for members in groups[kind].values():
            if len(members) < args.min_members:
                continue
            todo = [m for m in members if not m[4]]
            if not todo:
                continue
            rows.append((sum(m[1] for m in todo), len(members), len(todo), members))
        rows.sort(reverse=True)
        total = sum(r[0] for r in rows)
        print(f"\n{BOLD}{kind}{RESET}  {len(rows)} families, "
              f"{total} bytes unconverted")
        print(f"{DIM}  bytes  members  todo  size  first member{RESET}")
        for gained, n, todo, members in rows[:20]:
            a, size, name, unit, _ = members[0]
            print(f"  {gained:>6}  {n:>7}  {todo:>4}  {size:>4}  "
                  f"0x{a:08X} {name} [{unit}]")
    return 0


if __name__ == "__main__":
    import _venv
    _venv.reexec()
    sys.exit(main())
