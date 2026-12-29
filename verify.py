#!/usr/bin/env python3
"""Compare the rebuilt images against the ones extracted from the user's disc.

The boot program always, image and executable; each other program of the
project file that `make setup` has extracted (disc/<release>/<name>.text and
.exe), as both its image and its PS-X EXE. With --require-all, every
program selected for the release must have been extracted.
"""
import argparse
import hashlib
import json
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import project  # noqa: E402
from psxexe import HEADER_SIZE  # noqa: E402

P = project.load()

GREEN, RED, YELLOW, RESET = "\033[32m", "\033[31m", "\033[33m", "\033[0m"


def clusters(a, b, gap=16):
    """Group differences for display without storing every offset."""
    runs = []
    start = prev = None
    count = 0
    for i, (x, y) in enumerate(zip(a, b)):
        if x == y:
            continue
        count += 1
        if prev is None or i - prev > gap:
            if prev is not None:
                runs.append((start, prev))
            start = i
        prev = i
    if len(a) != len(b):
        tail = min(len(a), len(b))
        count += abs(len(a) - len(b))
        if prev is None or tail - prev > gap:
            if prev is not None:
                runs.append((start, prev))
            start = tail
        prev = max(len(a), len(b)) - 1
    if prev is not None:
        runs.append((start, prev))
    return runs, count


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("region", nargs="?", default=P.reference)
    ap.add_argument("--verbose", action="store_true")
    ap.add_argument("--require-all", action="store_true",
                    help="fail if any program of this release is missing from the extraction")
    args = ap.parse_args()

    man_path = os.path.join(REPO, "disc", args.region, "manifest.json")
    if not os.path.exists(man_path):
        sys.exit(f"no extracted disc for region {args.region!r}; run `make setup DISC=...`")
    with open(man_path) as f:
        manifest = json.load(f)
    boot = manifest["boot"]
    vram = manifest["exe"]["text_addr"]

    disc = os.path.join(REPO, "disc", args.region)
    build = os.path.join(REPO, "build", args.region)
    pairs = [
        ("image", os.path.join(disc, P.boot.name + ".text"),
         os.path.join(build, P.boot.name + ".text"), vram, 0),
        ("executable", os.path.join(disc, boot), os.path.join(build, boot), vram, HEADER_SIZE),
    ]
    for name in (p.name for p in P.region_programs(args.region) if not p.boot):
        want = os.path.join(disc, name + ".text")
        exe = os.path.join(disc, name + ".exe")
        if (not args.require_all and name not in manifest.get("programs", {})
                and not os.path.exists(want) and not os.path.exists(exe)):
            continue
        if not os.path.isfile(want) or not os.path.isfile(exe):
            sys.exit(f"incomplete extraction for {name}: need both .text and .exe")
        with open(exe, "rb") as f:
            base = int.from_bytes(f.read(0x1C)[0x18:0x1C], "little")
        pairs.append((name, want, os.path.join(build, name + ".text"), base, 0))
        pairs.append((name + ".exe", exe, os.path.join(build, name + ".exe"), base, HEADER_SIZE))

    ok = True
    for label, want, got, vram, header in pairs:
        if not os.path.exists(got):
            print(f"{YELLOW}  {label:<11} not built{RESET}")
            ok = False
            continue
        with open(want, "rb") as original, open(got, "rb") as rebuilt:
            a, b = original.read(), rebuilt.read()
        if a == b:
            print(f"{GREEN}  OK   {label:<11} {hashlib.sha1(b).hexdigest()}{RESET}")
            continue
        ok = False
        runs, nbytes = clusters(a, b)
        print(f"{RED}  FAIL {label:<11} {len(a)} vs {len(b)} bytes, "
              f"{nbytes} differing in {len(runs)} cluster(s){RESET}")
        if args.verbose:
            for s, e in runs[:20]:
                location = "header" if s < header else f"vram 0x{vram + s - header:08X}"
                print(f"         0x{s:06X}-0x{e:06X}  {location}  "
                      f"want {a[s:s + 8].hex()}  got {b[s:s + 8].hex()}")

    print()
    if ok:
        print(f"{GREEN}{P.name} [{args.region}] rebuilds byte-identical.{RESET}")
    else:
        print(f"{RED}Rebuild does not match. `make diff` for detail.{RESET}")
    return 0 if ok else 1


if __name__ == "__main__":
    import _venv
    _venv.reexec()
    sys.exit(main())
