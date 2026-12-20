#!/usr/bin/env python3
"""List the parked drafts that no longer compile against the current headers.

    tools/checkdrafts.py            # every drafts/*.c
    tools/checkdrafts.py -v         # with each draft's errors

A draft is written against the headers of its day. Later integrations change
a prototype or a variable's type, and the draft's own declaration then
conflicts with the header's, or a name it used is gone. Such a draft cannot
be retried, permuted (tools/permute.py) or integrated until it is brought up
to date, so do that first: this runs the build's two checks (the host
compiler's, then the period cpp and cc1: the project file's `[build]
compiler`, with the cpp defines it implies) on each draft and prints the ones
that fail with their first error. It also fails if a config/*/symbol_addrs*.txt
defines a name on more than one line (`make split` stops on that). Exit
status 1 if either check fails.
"""
import argparse, glob, os, re, subprocess, sys, tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import project  # noqa: E402
import rename  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
P = project.load()
GCC = P.toolchain()           # the project file's [build] compiler
# The same check as the build and tools/trycc.py.
CLANG = ["clang", "--target=mipsel-unknown-none-elf", "-std=gnu89", "-fsyntax-only",
         "-I" + os.path.join(REPO, P.include_root), "-DREGION_" + P.reference.upper(), "-D__GNUC__=2", "-Wno-everything",
         "-Werror=implicit-function-declaration", "-Werror=implicit-int",
         "-Werror=incompatible-pointer-types", "-Werror=int-conversion"]


def errors(draft):
    """The draft's error lines, host compiler first, then the period one."""
    r = subprocess.run(CLANG + [draft], capture_output=True, text=True)
    errs = [re.sub(r"^.*?error: ", "", l) for l in r.stderr.splitlines() if "error:" in l]
    if r.returncode or errs:
        return errs or [f"clang exited with status {r.returncode}"]
    with tempfile.TemporaryDirectory() as tmp:
        i = os.path.join(tmp, "t.i")
        r = subprocess.run([os.path.join(GCC, "cpp")] + list(P.cpp_flags) + list(P.cpp_defines)
                           + ["-DREGION_" + P.reference.upper(), "-I" + os.path.join(REPO, P.include_root), draft, i],
                           capture_output=True, text=True)
        if r.returncode:
            return r.stderr.strip().splitlines()[-1:] or ["cpp failed"]
        r = subprocess.run([os.path.join(GCC, "cc1"), "-quiet"] + list(P.cc1_flags)
                           + [i, "-o", os.devnull],
                           capture_output=True, text=True)
        errs = [l.split(": ", 1)[-1] for l in r.stderr.splitlines()
                if "warning:" not in l and "previous declaration" not in l
                and re.match(r".*:\d+: ", l)]
        if r.returncode and not errs:
            errs = ["cc1 exited with status %d" % r.returncode]
        return errs


def symbol_duplicates():
    """[(file, [names])] of the symbol files that define a name twice."""
    out = []
    for p in sorted(glob.glob(os.path.join(REPO, "config", "*", "symbol_addrs*.txt"))):
        d = rename.duplicate_symbols(open(p).read())
        if d:
            out.append((os.path.relpath(p, REPO), d))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("drafts", nargs="*", help="draft files (default: every drafts/*.c)")
    ap.add_argument("-v", action="store_true", help="print every error, not the first")
    args = ap.parse_args()
    drafts = args.drafts or sorted(glob.glob(os.path.join(REPO, "drafts", "*.c")))
    stale = 0
    for d in drafts:
        errs = errors(d)
        if not errs:
            continue
        stale += 1
        name = os.path.relpath(d, REPO)
        if args.v:
            print(name)
            for e in errs:
                print("   ", e)
        else:
            more = "" if len(errs) == 1 else f"  (+{len(errs) - 1})"
            print(f"{name}: {errs[0]}{more}")
    print(f"{stale} of {len(drafts)} drafts do not compile", file=sys.stderr)
    dups = symbol_duplicates()
    for path, names in dups:
        print(f"{path}: defined more than once: {', '.join(names)}")
    return 1 if stale or dups else 0


if __name__ == "__main__":
    import _venv
    _venv.reexec()
    sys.exit(main())
