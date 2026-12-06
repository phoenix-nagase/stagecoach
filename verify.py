#!/usr/bin/env python3
"""Compare the rebuilt images against the ones extracted from the user's disc.

The boot program always, image and executable; each other program of the
project file that `make setup` has extracted (disc/<release>/<name>.text and
.exe), as both its image and its PS-X EXE.
"""
import argparse
import hashlib
import json
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import project  # noqa: E402

P = project.load()

GREEN, RED, YELLOW, RESET = "\033[32m", "\033[31m", "\033[33m", "\033[0m"


def sha1(path):
    with open(path, "rb") as f:
        return hashlib.sha1(f.read()).hexdigest()


def clusters(a, b, gap=16):
    diff = [i for i in range(min(len(a), len(b))) if a[i] != b[i]]
    if not diff:
        return []
    runs, start, prev = [], diff[0], diff[0]
    for i in diff[1:]:
        if i - prev > gap:
            runs.append((start, prev))
            start = i
        prev = i
    runs.append((start, prev))
    return runs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("region", nargs="?", default=P.reference)
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args()

    man_path = os.path.join(REPO, "disc", args.region, "manifest.json")
    if not os.path.exists(man_path):
        sys.exit(f"no extracted disc for region {args.region!r}; run `make setup DISC=...`")
    manifest = json.load(open(man_path))
    boot = manifest["boot"]
    vram = manifest["exe"]["text_addr"]

    disc = os.path.join(REPO, "disc", args.region)
    build = os.path.join(REPO, "build", args.region)
    pairs = [
        ("image", os.path.join(disc, P.boot.name + ".text"),
         os.path.join(build, P.boot.name + ".text"), vram),
        ("executable", os.path.join(disc, boot), os.path.join(build, boot), vram),
    ]
    for name in (p.name for p in P.programs.values() if not p.boot):
        want = os.path.join(disc, name + ".text")
        if not os.path.exists(want):
            continue
        exe = os.path.join(disc, name + ".exe")
        base = int.from_bytes(open(exe, "rb").read(0x1C)[0x18:0x1C], "little")
        pairs.append((name, want, os.path.join(build, name + ".text"), base))
        pairs.append((name + ".exe", exe, os.path.join(build, name + ".exe"), base))

    ok = True
    for label, want, got, vram in pairs:
        if not os.path.exists(got):
            print(f"{YELLOW}  {label:<11} not built{RESET}")
            ok = False
            continue
        a, b = open(want, "rb").read(), open(got, "rb").read()
        if a == b:
            print(f"{GREEN}  OK   {label:<11} {sha1(got)}{RESET}")
            continue
        ok = False
        runs = clusters(a, b)
        nbytes = sum(e - s + 1 for s, e in runs)
        print(f"{RED}  FAIL {label:<11} {len(a)} vs {len(b)} bytes, "
              f"{nbytes} differing in {len(runs)} cluster(s){RESET}")
        if args.verbose:
            for s, e in runs[:20]:
                print(f"         0x{s:06X}-0x{e:06X}  vram 0x{vram + s:08X}  "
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
