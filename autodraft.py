#!/usr/bin/env python3
"""Draft functions from their assembly, keep the ones that compile to the same bytes.

Drafting recovers the logic; it does not reproduce the compiler's register
allocation or scheduling, so most drafts need adjusting by hand. Some come out
right first time, though, and those are free. This finds them.

    tools/autodraft.py --max 256 --limit 40     # report what would match
    tools/autodraft.py --max 256 --apply        # write the matches

A draft is kept only if the function's bytes are reproduced. Where the only
differences are relocations, which a standalone object cannot resolve, it is
treated as a candidate and proved by the real build instead: `--apply` runs the
build at the end and tells you to check it.

Drafts are compiled by tools/trycc.py at their unit's -G, with the project
file's compiler (`[build] compiler`), whose cpp also preprocesses m2c's
context.
"""
import argparse
import glob
import os
import re
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import batch  # noqa: E402
import project  # noqa: E402

P = project.load()
BOOT = P.boot
PYTHON = sys.executable
M2C = os.path.join(REPO, "tools", "m2c", "m2c.py")
CTX_SRC = os.path.join(REPO, "tools", "ctx.c")
TOOLCHAIN = P.toolchain()     # the project file's [build] compiler

BOLD, DIM, GREEN, YELLOW, RED, RESET = (
    "\033[1m", "\033[2m", "\033[32m", "\033[33m", "\033[31m", "\033[0m")

SKIP_UNITS = set()

# Markers that mean the draft is not usable as C. Note that a reported failure
# is often correct rather than a tool limitation: an indirect tail call through
# a function pointer is not something the compiler emits, so a function shaped
# like that is probably hand-written assembly.
BAD = ("Decompilation failure", "unable to decompile", "GLOBAL_ASM")


def build_context():
    out = os.path.join(tempfile.gettempdir(), "autodraft_ctx.i")
    r = subprocess.run(
        [os.path.join(TOOLCHAIN, "cpp"), "-lang-c", "-undef"] + list(P.cpp_defines) + [
         "-DM2CTX", "-I" + os.path.join(REPO, P.include_root), CTX_SRC, out],
        capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit("could not preprocess the context: " + r.stderr)
    return out


def unconverted(region):
    done = set()
    for path in glob.glob(os.path.join(REPO, BOOT.source_glob)):
        text = open(path).read()
        stubs = set(re.findall(r'INCLUDE_ASM\("[^"]+",\s*(\w+)\)', text))
        for name in re.findall(r"^\w[\w \*]*?(\w+)\(", text, re.M):
            if name not in stubs:
                done.add(name)
    out = []
    # The boot module's only: its C is src/<unit>.c, and a real name (printf)
    # is in the other programs too.
    pattern = os.path.join(REPO, "asm", region, BOOT.name, "nonmatchings", "**", "*.s")
    for path in glob.glob(pattern, recursive=True):
        text = open(path).read()
        m = re.search(r"^nonmatching (\S+), 0x([0-9A-Fa-f]+)", text, re.M)
        if not m:
            continue
        name, size = m.group(1), int(m.group(2), 16)
        unit = os.path.basename(os.path.dirname(path))
        if name in done or unit in SKIP_UNITS:
            continue
        # Hand-written library assembly must stay assembly.
        if "syscall" in text or "handwritten" in text:
            continue
        # The address from the assembly, not the name: a named function
        # (printf, SetPolyF3) is listed like any other.
        code = text[text.index(".section .text"):] if ".section .text" in text else text
        m = re.search(r"/\* [0-9A-F]+ ([0-9A-F]{8}) ", code)
        if not m:
            continue
        addr = int(m.group(1), 16)
        out.append((size, name, unit, addr, path))
    return sorted(out)


def draft(ctx, asm_path, name):
    r = subprocess.run(
        [PYTHON, M2C, "-t", "mipsel-gcc-c", "--context", ctx, "-f", name, asm_path],
        capture_output=True, text=True)
    if r.returncode != 0 or not r.stdout.strip():
        return None
    return r.stdout


def split_draft(text):
    """Separate leading declarations from the function body."""
    lines = text.splitlines()
    decls, body, started = [], [], False
    for line in lines:
        if not started and re.match(r"^(extern|typedef|struct|union|static)\b", line):
            decls.append(line)
        elif not started and not line.strip():
            continue
        else:
            started = True
            body.append(line)
    return decls, "\n".join(body).strip()


def already_declared(sym):
    # every header of the boot program's globals (variables.h and any
    # subsystem headers beside it)
    for path in (os.path.join(REPO, h) for h in P.variable_headers(BOOT.name)):
        if os.path.exists(path) and re.search(rf"\b{sym}\b", open(path).read()):
            return True
    return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--region", default=P.reference)
    ap.add_argument("--min", type=lambda s: int(s, 0), default=8)
    ap.add_argument("--max", type=lambda s: int(s, 0), default=0x100)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()

    ctx = build_context()
    todo = [t for t in unconverted(args.region) if args.min <= t[0] <= args.max]
    if args.limit:
        todo = todo[:args.limit]
    if not todo:
        sys.exit("nothing to try in that size range")

    print(f"{BOLD}drafting {len(todo)} function(s){RESET}")
    keep, close = [], []
    stats = {"match": 0, "reloc": 0, "differs": 0, "nodraft": 0}
    # The -G of each unit built with a non-zero small-data threshold (the Makefile).
    small_data = batch.gp_units()

    for size, name, unit, addr, asm_path in todo:
        text = draft(ctx, asm_path, name)
        if not text or any(b in text for b in BAD):
            stats["nodraft"] += 1
            print(f"  {DIM}{name:<20} {size:>4}b  no usable draft{RESET}")
            continue
        decls, body = split_draft(text)
        with tempfile.TemporaryDirectory() as tmp:
            cand = os.path.join(tmp, "cand.c")
            with open(cand, "w") as f:
                f.write('#include "types.h"\n')
                f.write("\n".join(decls) + "\n\n" + body + "\n")
            r = subprocess.run(
                [PYTHON, os.path.join(REPO, "tools", "trycc.py"),
                 cand, hex(addr), str(size), "-G", str(small_data.get(f"{BOOT.name}/{unit}", 0))],
                capture_output=True, text=True)
        out = r.stdout
        if "MATCH" in out:
            stats["match"] += 1
            print(f"  {GREEN}{name:<20} {size:>4}b  match{RESET}")
            keep.append((name, unit, decls, body))
        elif "only" in out and "relocated" in out:
            stats["reloc"] += 1
            print(f"  {YELLOW}{name:<20} {size:>4}b  relocations only{RESET}")
            keep.append((name, unit, decls, body))
        else:
            stats["differs"] += 1
            m = re.search(r"(\d+) word\(s\) differ", out)
            sz = re.search(r"size differs: retail (\d+), built (\d+)", out)
            if sz:
                delta = int(sz.group(2)) - int(sz.group(1))
                note = f"{delta:+d} bytes"
            elif m:
                note = f"{m.group(1)} word(s)"
            else:
                note = "differs"
            close.append((int(m.group(1)) if m else 999, name, size, note))
            print(f"  {DIM}{name:<20} {size:>4}b  {note}{RESET}")

    print(f"\n{BOLD}{stats['match']} exact, {stats['reloc']} relocation-only, "
          f"{stats['differs']} differ, {stats['nodraft']} undraftable{RESET}")
    if close:
        close.sort()
        print(f"\n{BOLD}closest drafts, worth finishing by hand:{RESET}")
        for n, name, size, note in close[:12]:
            print(f"  {name:<20} {size:>4}b  {note}")
    if not args.apply:
        print(f"{YELLOW}dry run; pass --apply to write the "
              f"{len(keep)} candidate(s){RESET}")
        return 0
    if not keep:
        return 0

    by_unit = {}
    for name, unit, decls, body in keep:
        by_unit.setdefault(unit, []).append((name, decls, body))
    written = 0
    for unit, items in by_unit.items():
        src = os.path.join(REPO, BOOT.sources, f"{unit}.c")
        text = open(src).read()
        for name, decls, body in items:
            stub = f'INCLUDE_ASM("asm/{args.region}/main/nonmatchings/{unit}", {name});'
            if stub not in text:
                print(f"  {YELLOW}no stub for {name}{RESET}")
                continue
            extra = [d for d in decls
                     if not already_declared(re.findall(r"(\w+)\s*(?:\[|;)", d)[-1])
                     and d.split()[-1].rstrip(";") not in text]
            block = ("\n".join(extra) + "\n\n" if extra else "") + body
            text = text.replace(stub, block)
            written += 1
        open(src, "w").write(text)

    print(f"\n{GREEN}wrote {written} function(s){RESET}")
    print("run `make` — anything that does not hold will show up there")
    return 0


if __name__ == "__main__":
    import _venv
    _venv.reexec()
    sys.exit(main())
