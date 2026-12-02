#!/usr/bin/env python3
"""Run decomp-permuter on a draft that is close to matching.

The permuter makes thousands of small rewrites of a C function (declaration
order, temporaries, operand order, loop forms), compiles each one and keeps
those whose assembly is closer to the target. It fits the drafts in
drafts/parked.txt whose note says the registers or the order of a few
instructions differ; it does not fix a wrong type or a wrong structure.

    tools/permute.py dat00 func_80052498                 # drafts/func_80052498.c
    tools/permute.py dat00 func_80052498 -j 8 --time 1800
    tools/permute.py dat00 func_80052498 --draft my.c --prepare   # only build the directory
    tools/permute.py --cc in.c out.o -G 8 [--expand-div]          # what compile.sh runs

It builds build/permute/<program>/<func>/ with what the permuter reads:
base.c (the draft after the preprocessor), target.o (the function's split
assembly, assembled), compile.sh (cc1, maspsx and as with the unit's flags)
and settings.toml, then runs tools/decomp-permuter/permuter.py on it for
--time seconds. Each improvement lands in an output-<score>-<n>/ directory
there, with the changed source and a diff.txt; score 0 is a match. The best
one's diff is printed. It is against preprocessed source, so carry the change
to the draft by hand and confirm it with tools/trycc.py. A lower score that is
not 0 is a lead, not a result: the permuter's rewrites are often artificial
(a `new_var` pointer), and what they show is which value's lifetime or order
the compiler is sensitive to.

tools/decomp-permuter is cloned by tools/get_toolchain.sh.
"""
import argparse
import glob
import os
import re
import shutil
import signal
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "tools"))
TOOLCHAIN = os.path.join(REPO, "tools", "toolchain", "gcc-2.7.2-psx")
PERMUTER = os.path.join(REPO, "tools", "decomp-permuter")
CROSS = "mipsel-linux-gnu-"
AS = [CROSS + "as", "-EL", "-march=r3000", "-mabi=32", "-I" + REPO,
      "-I" + os.path.join(REPO, "include"), "-no-pad-sections", "-O0"]


def run(cmd, **kw):
    r = subprocess.run(cmd, capture_output=True, text=True, errors="replace", **kw)
    if r.returncode != 0:
        sys.stderr.write(r.stdout + r.stderr)
        import trycc
        sys.exit(trycc.failure_message(cmd, r))
    return r


def compile_c(src, obj, g, expand_div, region="usa", unit=None):
    """Preprocessed C -> object, the way the Makefile builds a unit."""
    s, masm = obj + ".s", obj + ".masm"
    r = subprocess.run([os.path.join(TOOLCHAIN, "cc1"), "-quiet", "-O2", f"-G{g}",
                        src, "-o", s], capture_output=True, text=True)
    if r.returncode != 0:
        sys.stderr.write(r.stderr)
        return 1
    plain = os.path.join(REPO, "config", region, "plain_externs.txt")
    if g != "0" and os.path.exists(plain):
        from ungpopt import drop_externs
        from plainext import names_for
        prog, _, u = (unit or "").partition("/")
        lines = drop_externs(open(s).readlines(), names_for(prog, u, region))
        open(s, "w").writelines(lines)
    with open(masm, "w") as out:
        r = subprocess.run(
            [sys.executable, os.path.join(REPO, "tools", "maspsx", "maspsx.py"),
             "--aspsx-version=2.34", "--dont-expand-li", f"-G{g}"]
            + (["--expand-div"] if expand_div else []),
            stdin=open(s), stdout=out, stderr=subprocess.PIPE, text=True)
    if r.returncode != 0:
        sys.stderr.write(r.stderr)
        return 1
    r = subprocess.run(AS + [f"-G{g}", "-o", obj, masm], capture_output=True, text=True)
    sys.stderr.write(r.stderr)
    for f in (s, masm):
        os.remove(f)
    return r.returncode


def unit_flags(program, unit):
    from batch import gp_units
    g = "8" if f"{program}/{unit}" in gp_units() else "0"
    mk = open(os.path.join(REPO, "Makefile")).read()
    m = re.search(r"^EXPAND_DIV\s*:=\s*(.*)$", mk, re.M)
    rel = f"src/{unit}.c" if program == "main" else f"src/{program}/{unit}.c"
    return g, bool(m and rel in m.group(1).split())


def prepare(program, func, draft, region="usa"):
    hits = glob.glob(os.path.join(REPO, "asm", region, program, "nonmatchings", "*", func + ".s"))
    if len(hits) != 1:
        sys.exit(f"{func}: no split assembly in {program} (already in C, or run make split)")
    unit = os.path.basename(os.path.dirname(hits[0]))
    g, expand_div = unit_flags(program, unit)
    d = os.path.join(REPO, "build", "permute", program, func)
    for old in glob.glob(os.path.join(d, "output-*")):
        shutil.rmtree(old)
    os.makedirs(d, exist_ok=True)

    # base.c: the draft as the compiler sees it, without line markers.
    run([os.path.join(TOOLCHAIN, "cpp"), "-lang-c", "-undef", "-P", "-D__GNUC__=2",
         "-DPERMUTER", "-I" + os.path.join(REPO, "include"), draft,
         os.path.join(d, "base.c")])

    # target.o: the function's own assembly.
    tgt = os.path.join(d, "target.s")
    with open(tgt, "w") as f:
        f.write('.include "include/macro.inc"\n.set noat\n.set noreorder\n'
                '.section .text\n' + open(hits[0]).read())
    run(AS + [f"-G{g}", "-o", os.path.join(d, "target.o"), tgt], cwd=REPO)

    sh = os.path.join(d, "compile.sh")
    with open(sh, "w") as f:
        f.write("#!/bin/sh\n"
                f'exec "{sys.executable}" "{os.path.abspath(__file__)}" --cc "$1" "$3" '
                f'-G {g} --unit {program}/{unit}{" --expand-div" if expand_div else ""}\n')
    os.chmod(sh, 0o755)
    with open(os.path.join(d, "settings.toml"), "w") as f:
        f.write(f'func_name = "{func}"\ncompiler_type = "gcc"\n'
                f'objdump_command = "{CROSS}objdump -drz"\n')
    return d, unit, g, expand_div


def best(d):
    outs = []
    for p in glob.glob(os.path.join(d, "output-*")):
        m = re.match(r"output-(\d+)-(\d+)$", os.path.basename(p))
        if m:
            outs.append((int(m.group(1)), int(m.group(2)), p))
    return min(outs) if outs else None


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("program", nargs="?")
    ap.add_argument("func", nargs="?")
    ap.add_argument("--draft", help="C file holding the function (default drafts/<func>.c)")
    ap.add_argument("-j", type=int, default=max(1, (os.cpu_count() or 2) - 2))
    ap.add_argument("--time", type=int, default=900, help="seconds to search (default 900)")
    ap.add_argument("--prepare", action="store_true", help="build the directory, do not search")
    ap.add_argument("--cc", nargs=2, metavar=("IN", "OUT"), help=argparse.SUPPRESS)
    ap.add_argument("-G", default="0", help=argparse.SUPPRESS)
    ap.add_argument("--unit", help=argparse.SUPPRESS)
    ap.add_argument("--expand-div", action="store_true", help=argparse.SUPPRESS)
    args = ap.parse_args()

    if args.cc:
        sys.exit(compile_c(args.cc[0], args.cc[1], args.G, args.expand_div, unit=args.unit))
    if not (args.program and args.func):
        ap.error("program and function are required")
    if not os.path.isdir(PERMUTER):
        sys.exit("tools/decomp-permuter is missing; run tools/get_toolchain.sh")
    draft = args.draft or os.path.join(REPO, "drafts", args.func + ".c")
    if not os.path.exists(draft):
        alt = os.path.join(REPO, "drafts", f"{args.func}.{args.program}.c")
        draft = alt if os.path.exists(alt) else sys.exit(f"no draft at {draft}")
    d, unit, g, expand_div = prepare(args.program, args.func, draft)
    print(f"{args.func}: unit {unit}, -G{g}{', --expand-div' if expand_div else ''}; "
          f"{os.path.relpath(d, REPO)}")
    if args.prepare:
        return
    cmd = [sys.executable, os.path.join(PERMUTER, "permuter.py"), d,
           "-j", str(args.j), "--stop-on-zero"]
    log = open(os.path.join(d, "permuter.log"), "w")
    # The permuter runs until stopped. If this script is itself killed (a
    # caller's own timeout sends SIGTERM), take the permuter down with it
    # rather than leave it searching with no parent.
    proc = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT)
    signal.signal(signal.SIGTERM, lambda *_: (proc.kill(), sys.exit(143)))
    try:
        proc.wait(timeout=args.time)
    except subprocess.TimeoutExpired:
        pass
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    log.close()
    text = open(os.path.join(d, "permuter.log")).read()
    m = re.search(r"base score = (\d+)", text)
    if m:
        print("base score:", m.group(1))
    else:
        # The draft did not compile: say why (usually a declaration of its own
        # that a later header change conflicts with).
        err = [l.split(": ", 1)[-1] for l in text.splitlines()
               if re.match(r".*\.c:\d+: ", l) and "warning" not in l
               and "previous declaration" not in l]
        print("base score: ? the draft does not compile:", "; ".join(err[:3]) or "see permuter.log")
    b = best(d)
    if not b:
        print("no improvement found")
        return
    print(f"best score: {b[0]}  ({os.path.relpath(b[2], REPO)})")
    diff = os.path.join(b[2], "diff.txt")
    if os.path.exists(diff):
        print(open(diff).read()[:6000])

if __name__ == "__main__":
    import _venv
    _venv.reexec()
    main()
