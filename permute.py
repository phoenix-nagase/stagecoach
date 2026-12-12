#!/usr/bin/env python3
"""Run decomp-permuter on a draft that is close to matching.

The permuter makes thousands of small rewrites of a C function (declaration
order, temporaries, operand order, loop forms), compiles each one and keeps
those whose assembly is closer to the target. It fits the drafts in
drafts/parked.txt whose note says the registers or the order of a few
instructions differ; it does not fix a wrong type or a wrong structure.

Examples from Bellissima (programs main, dat00, dat01):

    tools/permute.py dat00 func_80052498                 # drafts/func_80052498.c
    tools/permute.py dat00 func_80052498 -j 8 --time 1800
    tools/permute.py dat00 hud_draw_main --draft aimed.c --time 46800 --best-only   # a long run
    tools/permute.py dat00 func_80052498 --draft my.c --prepare   # only build the directory
    tools/permute.py dat00 sup_order_layout --region fra   # drafts/fra/sup_order_layout.dat00.c
    tools/permute.py --cc in.c out.o -G 8 [--expand-div]          # what compile.sh runs

It builds build/permute/<program>/<func>/ with what the permuter reads:
base.c (the draft after the preprocessor), target.o (the function's split
assembly, assembled), compile.sh (cc1, maspsx and as with the unit's flags;
the compiler and its cpp defines are the project file's `[build] compiler`)
and settings.toml, then runs tools/decomp-permuter/permuter.py on it for
--time seconds. Each improvement lands in an output-<score>-<n>/ directory
there, with the changed source and a diff.txt; score 0 is a match. The best
one's diff is printed. It is against preprocessed source, so carry the change
to the draft by hand and confirm it with tools/trycc.py. A lower score that is
not 0 is a lead, not a result: the permuter's rewrites are often artificial
(a `new_var` pointer), and what they show is which value's lifetime or order
the compiler is sensitive to.

--time (default 900 seconds) is a hard limit: the permuter and every worker
it started are killed when it runs out, on Ctrl-C, or when this script is
stopped by SIGTERM or SIGALRM, so nothing is left searching. No outer
`timeout` is needed (macOS has none); where a caller wants one anyway,
`perl -e 'alarm N; exec @ARGV' tools/permute.py ...` stands in for it.

For a long run, --best-only keeps only new best scores (and ties with them);
otherwise every improvement on the base is saved, each a copy of the whole
preprocessed source. To aim the search at one part of a large function, wrap
that part of a copy of the draft in PERM_RANDOMIZE( ... ) and pass it with
--draft: the permuter then rewrites only there.

With --region the target is that release's split (asm/<region>), the draft
defaults to drafts/<region>/<func>.<program>.c, the release's REGION_ macro is
defined as the Makefile does, and the directory is
build/permute/<region>/<program>/<func>/. A draft without #include lines (the
release drafts hold the function alone) is compiled inside its unit's C:
base.c is the unit after the preprocessor with every other function's body
taken out, then the draft.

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
import project  # noqa: E402

P = project.load()
REF = P.reference
TOOLCHAIN = P.toolchain()     # the project file's [build] compiler
PERMUTER = os.path.join(REPO, "tools", "decomp-permuter")
CROSS = "mipsel-linux-gnu-"


def run(cmd, **kw):
    r = subprocess.run(cmd, capture_output=True, text=True, errors="replace", **kw)
    if r.returncode != 0:
        sys.stderr.write(r.stdout + r.stderr)
        import trycc
        sys.exit(trycc.failure_message(cmd, r))
    return r


def compile_c(src, obj, g, expand_div):
    """Preprocessed C -> object, the way the Makefile builds a unit."""
    import trycc
    s, masm = obj + ".s", obj + ".masm"
    r = subprocess.run(trycc.cc1_cmd(os.path.join(TOOLCHAIN, "cc1"), g) + [src, "-o", s],
                       capture_output=True, text=True)
    if r.returncode != 0:
        sys.stderr.write(r.stderr)
        return 1
    with open(masm, "w") as out:
        r = subprocess.run(trycc.maspsx_cmd(g, expand_div),
                           stdin=open(s), stdout=out, stderr=subprocess.PIPE, text=True)
    if r.returncode != 0:
        sys.stderr.write(r.stderr)
        return 1
    r = subprocess.run(trycc.AS_CMD + ["-o", obj, masm], capture_output=True, text=True)
    sys.stderr.write(r.stderr)
    for f in (s, masm):
        os.remove(f)
    return r.returncode


def unit_flags(program, unit):
    from batch import gp_units
    g = str(gp_units().get(f"{program}/{unit}", 0))
    mk = open(os.path.join(REPO, "Makefile")).read()
    m = re.search(r"^EXPAND_DIV\s*:=\s*(.*)$", mk, re.M)
    rel = os.path.join(P.program(program).sources, unit + ".c")
    return g, bool(m and rel in m.group(1).split())


def unit_source(program, unit):
    return os.path.join(REPO, P.program(program).sources, unit + ".c")


def strip_bodies(text, keep):
    """Preprocessed C with every function body but keep's replaced by ';'.
    A body is a top-level '{' after ')'; an initialiser's '{' follows '='.
    Braces inside string and character literals are skipped."""
    out, last, depth, start, i, n = [], 0, 0, 0, 0, len(text)
    decl = 0          # where the current top-level declaration began
    while i < n:
        c = text[i]
        if c in "\"'":
            i += 1
            while i < n and text[i] != c:
                i += 2 if text[i] == "\\" else 1
        elif c == "{":
            if depth == 0:
                start = i
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                head = text[decl:start]
                m = re.search(r"(\w+)\s*\((?:[^()]|\([^()]*\))*\)\s*$", head)
                if m and m.group(1) != keep:
                    out.append(text[last:start].rstrip() + ";")
                    last = i + 1
                decl = i + 1
        elif c == ";" and depth == 0:
            decl = i + 1
        i += 1
    out.append(text[last:])
    return "".join(out)


def prepare(program, func, draft, region=REF):
    import trycc
    hits = glob.glob(os.path.join(REPO, "asm", region, program, "nonmatchings", "*", func + ".s"))
    if len(hits) != 1:
        sys.exit(f"{func}: no split assembly in {program} for {region} "
                 "(already in C, or run make split)")
    unit = os.path.basename(os.path.dirname(hits[0]))
    g, expand_div = unit_flags(program, unit)
    parts = ["build", "permute"] + ([] if region == REF else [region]) + [program, func]
    d = os.path.join(REPO, *parts)
    for old in glob.glob(os.path.join(d, "output-*")):
        shutil.rmtree(old)
    os.makedirs(d, exist_ok=True)

    # base.c: the draft as the compiler sees it, without line markers. A
    # draft of the function alone is compiled inside its unit.
    src = draft
    whole = re.search(r"^\s*#\s*include\b", open(draft).read(), re.M)
    if not whole:
        src = os.path.join(d, "draft_in_unit.c")
        with open(src, "w") as f:
            f.write(open(unit_source(program, unit)).read() + "\n" + open(draft).read())
    cpp = [os.path.join(TOOLCHAIN, "cpp"), "-lang-c", "-undef", "-P"] + list(P.cpp_defines) + [
           "-DPERMUTER", trycc.region_def(region), "-I" + os.path.join(REPO, "include")]
    base = os.path.join(d, "base.c")
    run(cpp + [src, base])
    if not whole:
        text = strip_bodies(open(base).read(), func)
        open(base, "w").write(text)

    # target.o: the function's own assembly.
    tgt = os.path.join(d, "target.s")
    with open(tgt, "w") as f:
        f.write('.include "include/macro.inc"\n.set noat\n.set noreorder\n'
                '.section .text\n' + open(hits[0]).read())
    import trycc
    run(trycc.AS_CMD + ["-o", os.path.join(d, "target.o"), tgt], cwd=REPO)

    sh = os.path.join(d, "compile.sh")
    with open(sh, "w") as f:
        f.write("#!/bin/sh\n"
                f'exec "{sys.executable}" "{os.path.abspath(__file__)}" --cc "$1" "$3" '
                f'-G {g}{" --expand-div" if expand_div else ""}\n')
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
    ap.add_argument("--draft", help="C file holding the function (default drafts/<func>.c, "
                    "or drafts/<region>/<func>.<program>.c with --region)")
    ap.add_argument("--region", default=REF,
                    help=f"release whose assembly is the target (default {REF})")
    ap.add_argument("-j", type=int, default=max(1, (os.cpu_count() or 2) - 2))
    ap.add_argument("--time", type=int, default=900, help="seconds to search (default 900)")
    ap.add_argument("--prepare", action="store_true", help="build the directory, do not search")
    ap.add_argument("--best-only", action="store_true",
                    help="save only new best scores (for long runs)")
    ap.add_argument("--cc", nargs=2, metavar=("IN", "OUT"), help=argparse.SUPPRESS)
    ap.add_argument("-G", default="0", help=argparse.SUPPRESS)
    ap.add_argument("--expand-div", action="store_true", help=argparse.SUPPRESS)
    args = ap.parse_args()

    if args.cc:
        sys.exit(compile_c(args.cc[0], args.cc[1], args.G, args.expand_div))
    if not (args.program and args.func):
        ap.error("program and function are required")
    if not os.path.isdir(PERMUTER):
        sys.exit("tools/decomp-permuter is missing; run tools/get_toolchain.sh")
    if args.region != REF and not args.draft:
        args.draft = os.path.join(REPO, "drafts", args.region, f"{args.func}.{args.program}.c")
    draft = args.draft or os.path.join(REPO, "drafts", args.func + ".c")
    if not os.path.exists(draft):
        alt = os.path.join(REPO, "drafts", f"{args.func}.{args.program}.c")
        draft = alt if os.path.exists(alt) else sys.exit(f"no draft at {draft}")
    d, unit, g, expand_div = prepare(args.program, args.func, draft, args.region)
    print(f"{args.func}: unit {unit}, -G{g}{', --expand-div' if expand_div else ''}; "
          f"{os.path.relpath(d, REPO)}")
    if args.prepare:
        return
    cmd = [sys.executable, os.path.join(PERMUTER, "permuter.py"), d,
           "-j", str(args.j), "--stop-on-zero"] + (["--best-only"] if args.best_only else [])
    log = open(os.path.join(d, "permuter.log"), "w")
    # The permuter runs until stopped: --time is the hard limit, so no
    # `timeout` around this is needed (macOS has none). It and its workers
    # run in a process group of their own, and the whole group is killed at
    # the limit, on Ctrl-C, or when this script is itself stopped (SIGTERM,
    # or SIGALRM from `perl -e 'alarm N; exec @ARGV'`, a caller's own limit),
    # rather than left searching with no parent.
    proc = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)

    stopped = []

    def stop():
        if stopped:
            return
        stopped.append(1)
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass            # the group is gone already
        proc.wait()

    for sig in (signal.SIGTERM, signal.SIGALRM, signal.SIGHUP):
        signal.signal(sig, lambda n, _: (stop(), sys.exit(128 + n)))
    try:
        proc.wait(timeout=args.time)
    except subprocess.TimeoutExpired:
        pass
    finally:
        stop()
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
