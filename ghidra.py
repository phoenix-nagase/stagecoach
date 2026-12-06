#!/usr/bin/env python3
"""Ghidra's decompilation of a program's functions, as a second opinion to m2c.

m2c (tools/autodraft.py) writes C shaped like the assembly, which is the right
start for a matching draft. Ghidra's decompiler follows values through the
whole function, so it is often clearer about what a large function does:
which arguments it takes, what a structure looks like, where a loop really
ends. Its output is for reading, not for matching.

    tools/ghidra.py <program>                  # analyse the program, export every function
    tools/ghidra.py <program> <function>       # print one function's decompilation
    tools/ghidra.py <program> --force          # analyse again (after renames or new symbols)
    tools/ghidra.py <program> --check-protos   # where Ghidra and functions.h disagree

It imports the linked ELF (build/<region>/<program>.elf), which carries every
function and global by name, sets $gp, runs Ghidra's analysis headless and
writes build/ghidra/<program>/<name>.c. The analysis takes a few minutes per
program and is kept until --force.

--check-protos lists the functions whose prototype in the program's
functions.h says `void` where Ghidra sees a value returned, or has fewer
parameters than Ghidra sees used. Ghidra guesses, so each line is a lead to
check in the assembly, not a correction; but a callee declared `void` that
returns a value changes how its callers compile, and that has parked callers
before.

Needs Ghidra: `brew install ghidra` (it brings its Java runtime), or set
GHIDRA_HOME and JAVA_HOME.
"""
import argparse
import glob
import os
import re
import shutil
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import project  # noqa: E402

P = project.load()
BOOT = P.boot
GP_VALUE = {p.name: p.gp for p in P.programs.values()}


def find_headless():
    home = os.environ.get("GHIDRA_HOME")
    cands = [os.path.join(home, "support", "analyzeHeadless")] if home else []
    cands += ["/usr/local/opt/ghidra/libexec/support/analyzeHeadless",
              "/opt/homebrew/opt/ghidra/libexec/support/analyzeHeadless"]
    for c in reversed(cands):
        if os.path.exists(c):
            return c
    sys.exit("Ghidra not found: brew install ghidra, or set GHIDRA_HOME")


def java_env():
    env = dict(os.environ)
    if "JAVA_HOME" not in env:
        for j in ("/opt/homebrew/opt/openjdk@25", "/usr/local/opt/openjdk@25",
                  "/opt/homebrew/opt/openjdk@21", "/usr/local/opt/openjdk@21"):
            if os.path.exists(os.path.join(j, "bin", "java")):
                env["JAVA_HOME"] = j
                env["PATH"] = os.path.join(j, "bin") + os.pathsep + env["PATH"]
                break
    return env


def check_protos(program, out):
    own = P.own_include(program)
    hdr = os.path.join(REPO, own, "functions.h") if own else ""
    if not os.path.exists(hdr):
        sys.exit(f"{program} has no include/{program}/functions.h")
    protos = {}
    for line in open(hdr):
        m = re.match(r"\s*(?:extern\s+)?([\w\s\*]+?)\s*\b(\w+)\s*\(([^)]*)\)\s*;", line)
        if not m:
            continue
        ret, name, args = m.group(1).strip(), m.group(2), m.group(3).strip()
        n = None if args == "" or "..." in args else 0 if args == "void" else len(args.split(","))
        protos[name] = (ret == "void", n)
    src = P.program(program).source_glob
    stubs = set()
    for path in glob.glob(os.path.join(REPO, src)):
        stubs |= set(re.findall(r'INCLUDE_ASM\("[^"]+",\s*(\w+)\)', open(path).read()))
    for path in sorted(glob.glob(os.path.join(out, "*.c"))):
        name = os.path.basename(path)[:-2]
        if name not in protos:
            continue
        m = re.search(r"^(\w[\w\s\*]*?)\s+" + re.escape(name) + r"\(([^)]*)\)", open(path).read(), re.M)
        if not m:
            continue
        args = m.group(2).strip()
        seen = 0 if args in ("", "void") else len(args.split(","))
        void, n = protos[name]
        where = "assembly" if name in stubs else "C"
        if void and m.group(1).strip() != "void":
            print(f"{name}\t{where}\theader void, Ghidra sees a return value")
        if n is not None and seen > n:
            print(f"{name}\t{where}\theader {n} parameters, Ghidra sees {seen}")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("program", choices=sorted(GP_VALUE))
    ap.add_argument("func", nargs="?")
    ap.add_argument("--region", default=P.reference)
    ap.add_argument("--force", action="store_true", help="analyse and export again")
    ap.add_argument("--check-protos", action="store_true",
                    help="list prototypes Ghidra's reading disagrees with")
    args = ap.parse_args()

    out = os.path.join(REPO, "build", "ghidra", args.program)
    if args.force or not glob.glob(os.path.join(out, "*.c")):
        elf = os.path.join(REPO, "build", args.region, f"{args.program}.elf")
        if not os.path.exists(elf):
            sys.exit(f"no {os.path.relpath(elf, REPO)}; run make first")
        proj = os.path.join(REPO, "build", "ghidra", "project")
        os.makedirs(proj, exist_ok=True)
        shutil.rmtree(out, ignore_errors=True)
        cmd = [find_headless(), proj, args.program, "-import", elf, "-overwrite",
               "-scriptPath", os.path.join(REPO, "tools", "ghidra"),
               "-preScript", "DecompSetGp.java", f"{GP_VALUE[args.program]:x}",
               "-postScript", "DecompExport.java", out]
        log = os.path.join(REPO, "build", "ghidra", f"{args.program}.log")
        with open(log, "w") as f:
            r = subprocess.run(cmd, stdout=f, stderr=subprocess.STDOUT, env=java_env())
        tail = [l for l in open(log, errors="replace") if "exported" in l or "ERROR" in l]
        print("".join(tail[-5:]).strip() or f"see {os.path.relpath(log, REPO)}")
        if r.returncode != 0 or not glob.glob(os.path.join(out, "*.c")):
            sys.exit(f"Ghidra failed; see {os.path.relpath(log, REPO)}")
    if args.check_protos:
        check_protos(args.program, out)
    elif args.func:
        path = os.path.join(out, args.func + ".c")
        if not os.path.exists(path):
            sys.exit(f"no decompilation for {args.func} (try --force after a rename)")
        sys.stdout.write(open(path).read())
    else:
        print(f"{len(glob.glob(os.path.join(out, '*.c')))} functions in {os.path.relpath(out, REPO)}")


if __name__ == "__main__":
    import _venv
    _venv.reexec()
    main()
