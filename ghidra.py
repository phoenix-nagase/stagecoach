#!/usr/bin/env python3
"""Ghidra's decompilation of a program's functions, as a second opinion to m2c.

m2c (tools/autodraft.py) writes C shaped like the assembly, which is the right
start for a matching draft. Ghidra's decompiler follows values through the
whole function, so it is often clearer about what a large function does:
which arguments it takes, what a structure looks like, where a loop really
ends. Its output is for reading, not for matching.

    tools/ghidra.py <program>                  # analyse the program, export every function
    tools/ghidra.py <program> <function>       # print one function's decompilation
    tools/ghidra.py <program> --force          # analyse again (after upgrading Ghidra)
    tools/ghidra.py <program> --check-protos   # where Ghidra and functions.h disagree

It imports a temporary copy of build/<region>/<program>.elf without the
.NON_MATCHING markers over code, sets $gp, runs Ghidra headless and
writes build/ghidra/<program>/<name>.c. The analysis takes a few minutes per
program. Changing the ELF, region, $gp or data islands refreshes the cache.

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
import hashlib
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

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
    for c in cands:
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


def exported_paths(out):
    # DecompExport adds an address suffix for collisions on case-insensitive volumes.
    paths = {}
    for path in sorted(Path(out).glob("*.c")):
        name = re.sub(r"@0x[0-9a-f]+$", "", path.stem)
        # Distinct local functions may have exactly the same spelling.
        paths[path.stem if name in paths else name] = path
    return paths


def check_protos(program, out):
    hdr = os.path.join(REPO, P.program(program).functions)
    if not os.path.exists(hdr):
        sys.exit(f"{program} has no {P.program(program).functions}")
    protos = {}
    for line in Path(hdr).read_text().splitlines():
        m = re.match(r"\s*(?:extern\s+)?([\w\s\*]+?)\s*\b(\w+)\s*\(([^)]*)\)\s*;", line)
        if not m:
            continue
        ret, name, args = m.group(1).strip(), m.group(2), m.group(3).strip()
        n = None if args == "" or "..." in args else 0 if args == "void" else len(args.split(","))
        protos[name] = (ret == "void", n)
    src = P.program(program).source_glob
    stubs = set()
    for path in glob.glob(os.path.join(REPO, src)):
        stubs |= set(re.findall(r'INCLUDE_ASM\("[^"]+",\s*(\w+)\)', Path(path).read_text()))
    for name, path in sorted(exported_paths(out).items()):
        if name not in protos:
            continue
        m = re.search(r"^[ \t]*(\w[\w \t\*]*?)\b" + re.escape(name) + r"\(([^)]*)\)", path.read_text(), re.M)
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


def data_islands(program):
    """Some embedded data carries a function symbol for the matching build."""
    parked = Path(REPO, "drafts", "parked.txt")
    if not parked.is_file():
        return set()
    import tags
    return {name for prog, name, labels, _ in tags.parked_rows(parked.read_text())
            if prog == program and "asm:data" in labels}


def analysis_elf(elf, directory, data):
    """Remove conflicting names only in the copy imported by Ghidra."""
    table = subprocess.check_output(["mipsel-linux-gnu-readelf", "-sW", elf], text=True)
    functions = set()
    markers = set()
    for line in table.splitlines():
        cols = line.split()
        if len(cols) < 8 or not cols[6].isdigit():
            continue
        name = cols[7]
        if cols[3] == "FUNC" and not name.endswith(".NON_MATCHING"):
            functions.add(name)
        elif name.endswith(".NON_MATCHING"):
            markers.add(name)
    islands = functions & data
    functions -= islands
    # Marker objects hide functions. Compiler and linker labels can also
    # become primary names, causing distinct exports to overwrite each other.
    skip = {"gcc2_compiled.", "__gnu_compiled_c", elf.stem + "_TEXT_START",
            elf.stem + "_RODATA_END"}
    skip.update(markers & {name + ".NON_MATCHING" for name in functions})
    # Data embedded in code keeps its OBJECT marker instead of the FUNC alias.
    skip.update(islands)
    target = directory / elf.name
    if target.resolve() == elf.resolve():
        raise ValueError("analysis copy must be separate from the build ELF")
    subprocess.run(["mipsel-linux-gnu-objcopy",
                    *("--strip-symbol=" + name for name in sorted(skip)), elf, target],
                   check=True)
    return target, functions


def export_index(out):
    """Detect removed or replaced filenames without reading every C file."""
    return "\n".join(sorted(p.name for p in Path(out).glob("*.c")))


def export(program, region, force=False):
    elf = Path(REPO, "build", region, program + ".elf")
    if not elf.is_file():
        sys.exit(f"no {elf.relative_to(REPO)}; run make first")
    root = Path(REPO, "build", "ghidra")
    out = root / program
    override = P.region_gp(program, region, root=REPO)
    gp = f"{GP_VALUE[program] if override is None else override:x}"
    data = data_islands(program)
    key = f"v2 {region} {gp} {sorted(data)} {hashlib.sha256(elf.read_bytes()).hexdigest()}"
    stamp = out / ".source"
    if not force and stamp.is_file():
        source, _, index = stamp.read_text().partition("\n")
        if source == key and index and index == export_index(out):
            missing = out / "missing.txt"
            if missing.is_file():
                print(f"warning: incomplete export; see {missing.relative_to(REPO)}", file=sys.stderr)
            return out

    proj = root / "project"
    proj.mkdir(parents=True, exist_ok=True)
    log = root / (program + ".log")
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        clean, expected = analysis_elf(elf, Path(tmp), data)
        staged = Path(tmp, "exports")
        cmd = [find_headless(), proj, program, "-import", clean, "-overwrite",
               "-scriptPath", Path(REPO, "tools", "ghidra"),
               "-preScript", "DecompSetGp.java", gp,
               "-postScript", "DecompExport.java", staged]
        with log.open("w") as f:
            r = subprocess.run(cmd, stdout=f, stderr=subprocess.STDOUT, env=java_env())
        report = log.read_text(errors="replace")
        tail = [line for line in report.splitlines()
                if "exported" in line or "ERROR" in line]
        print("\n".join(tail[-5:]) or f"see {log.relative_to(REPO)}", file=sys.stderr)
        exported = exported_paths(staged)
        summary = re.search(r"exported (\d+) functions, (\d+) failed", report)
        if (r.returncode or not exported or not summary
                or not re.search(rf"initialized gp 0x{gp}\b", report)
                or int(summary[1]) != len(exported)):
            sys.exit(f"Ghidra failed; see {log.relative_to(REPO)}")
        missing = sorted(expected - exported.keys())
        print(f"{len(expected) - len(missing)}/{len(expected)} named ELF functions exported", file=sys.stderr)
        if missing:
            print("warning: missing exports: " + ", ".join(missing[:10]), file=sys.stderr)
            (staged / "missing.txt").write_text("\n".join(missing) + "\n")
        (staged / ".source").write_text(f"{key}\n{export_index(staged)}")
        previous = Path(tmp, "previous")
        if out.exists():
            out.rename(previous)
        try:
            staged.rename(out)
        except OSError:
            if previous.exists():
                previous.rename(out)
            raise
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("program", choices=sorted(GP_VALUE))
    ap.add_argument("func", nargs="?")
    ap.add_argument("--region", choices=P.release_tags(), default=P.reference)
    ap.add_argument("--force", action="store_true", help="analyse and export again")
    ap.add_argument("--check-protos", action="store_true",
                    help="list prototypes Ghidra's reading disagrees with")
    args = ap.parse_args()

    if args.func and args.check_protos:
        ap.error("choose one function or --check-protos")
    out = export(args.program, args.region, args.force)
    if args.check_protos:
        check_protos(args.program, out)
    elif args.func:
        path = exported_paths(out).get(args.func)
        if path is None:
            sys.exit(f"no decompilation for {args.func} (try --force after a rename)")
        sys.stdout.write(path.read_text())
    else:
        print(f"{len(exported_paths(out))} functions in {os.path.relpath(out, REPO)}")


if __name__ == "__main__":
    import _venv
    _venv.reexec()
    main()
