#!/usr/bin/env python3
"""Rename a function (or other symbol) in one program, and its twins.

    tools/rename.py dat00 func_8009DE6C printf
    tools/rename.py --table names.txt         # `program old new` per line, # comments
    tools/rename.py dat00 func_X Name --dry-run --no-twins
    tools/rename.py --table names.txt --split # run make split and make afterwards

Programs are main (the boot module), dat00 and dat01. For each rename:

- the symbol's line in config/usa/symbol_addrs*.txt of that program is
  rewritten, keeping its address, attributes and trailing comment; a symbol
  that had no line gets one (`type:func` for a function, no type for data; a
  symbol past the end of the image, a .bss object, also gets `segment:<name>`,
  which splat wants for a symbol it cannot place). A line inside the block tools/twins.py
  --write-names generates moves out of it, above the block, since that block is
  rewritten from the source program's names and would otherwise lose it;
- every whole-word use is rewritten in src/, include/, drafts/ (file names
  too, and the program's rows of parked.txt and tried.tsv; a draft of a
  function with a real name is drafts/<name>.<program>.c, see draft_path),
  docs/ and README.md, and in the regexes of config/tags_allow.txt whose
  path is one of the files rewritten, and in the comments of the program's
  split config (config/<region>/<program>.yaml). An address name (func_XXXXXXXX, D_XXXXXXXX) is rewritten
  everywhere when no other program uses the same name; any other name is
  rewritten only in the program's own files (src/<program>/,
  include/<program>/, its doc), and its uses in shared files are listed for a
  hand edit;
- the twins of a function in the other programs (tools/twins.py: identical
  code with the relocated fields masked, or the address map the calls imply)
  get the same name in their own program, unless --no-twins. A twin that
  already has another real name is left as it is and reported.

Refused: a new name that already names a different address in the program,
and the names GCC 2.7.2 expands as built-ins (memcpy, strlen, abs, ...),
since a call by such a name can change the code at the call site; pass
--allow-builtin to rename anyway once a build has shown it changes nothing.

Names do not reach the image, but the assembly files splat writes are named
after the symbols, so `make split` must follow (--split runs it, then make).
The twin search reads the linked ELFs: run make before renaming.

Also importable: lookup(program, name) and symbols(program) are what the other
tools use to get a function's address from the symbol files instead of its
name.
"""
import argparse
import fnmatch
import glob
import os
import re
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

PROGRAMS = ("main", "dat00", "dat01")
SYMFILE = {"main": "symbol_addrs.txt", "dat00": "symbol_addrs.dat00.txt",
           "dat01": "symbol_addrs.dat01.txt"}
# Code of each program, [start, end): the three do not overlap, so an address
# name in one of these ranges names a function of that program only.
TEXT = {"main": (0x801CB60C, 0x801DCB38), "dat00": (0x8001BF24, 0x800B7088),
        "dat01": (0x80160CBC, 0x80182A40)}
# Names cc1 2.7.2 (no -fno-builtin in the Makefile) expands or folds at a call.
BUILTINS = {"exit", "abort", "memcpy", "memcmp", "memset", "strcpy", "strcmp", "strlen", "abs",
            "labs", "fabs", "sqrt", "sin", "cos", "alloca", "ffs",
            "__builtin_alloca"}
ADDR_NAME = re.compile(r"(?:func|D|jtbl)_([0-9A-Fa-f]{8})")
SYMLINE = re.compile(r"^(\s*)(\w+)(\s*=\s*)(0x[0-9A-Fa-f]+)(\s*;.*)$")
BEGIN = "// --- twins.py: begin"
END = "// --- twins.py: end ---"
SECTION = "// Names given with tools/rename.py, in address order."
OWN_DOC = {"main": "docs/executable.md", "dat00": "docs/dat00.md",
           "dat01": "docs/dat01.md"}


def symfile(program, region="usa"):
    return os.path.join(REPO, "config", region, SYMFILE[program])


def duplicate_symbols(text):
    """Names a symbol file's text defines on more than one non-comment line;
    splat stops with "Duplicate symbol detected" on such a file."""
    seen, dup = set(), set()
    for line in text.splitlines():
        m = re.match(r"\s*(\w+)\s*=", line)
        if m:
            (dup if m.group(1) in seen else seen).add(m.group(1))
    return sorted(dup)


def symbols(program, region="usa"):
    """name -> address, from the program's symbol file."""
    out = {}
    path = symfile(program, region)
    if os.path.exists(path):
        for line in open(path):
            m = SYMLINE.match(line.rstrip("\n"))
            if m:
                out.setdefault(m.group(2), int(m.group(4), 16))
    return out


def asm_address(program, name, region="usa"):
    """The address of a function from its split assembly, if it has a file."""
    found = glob.glob(os.path.join(REPO, "asm", region, program, "nonmatchings",
                                   "*", name + ".s"))
    for path in found:
        text = open(path).read()
        code = text[text.index(".section .text"):] if ".section .text" in text else text
        m = re.search(r"/\* [0-9A-F]+ ([0-9A-F]{8}) ", code)
        if m:
            return int(m.group(1), 16)
    return None


def elf_symbols(program, region="usa"):
    """name -> address of the global symbols in the program's linked ELF."""
    elf = os.path.join(REPO, "build", region, f"{program}.elf")
    out = {}
    if not os.path.exists(elf):
        return out
    r = subprocess.run(["mipsel-linux-gnu-readelf", "-sW", elf],
                       capture_output=True, text=True)
    for line in r.stdout.splitlines():
        c = line.split()
        if len(c) >= 8 and c[4] in ("GLOBAL", "WEAK") and c[6] != "UND":
            if not c[7].endswith(".NON_MATCHING"):
                out.setdefault(c[7], int(c[1], 16))
    return out


def lookup(program, name, region="usa"):
    """A symbol's address: the symbol file, else the split assembly, else what
    an address name says. None if none of them knows it."""
    a = symbols(program, region).get(name)
    if a is None:
        a = asm_address(program, name, region)
    if a is None:
        m = ADDR_NAME.fullmatch(name)
        if m:
            a = int(m.group(1), 16)
    return a


# ------------------------------------------------------------------ twins

class Twins:
    """Function twins between programs, from tools/twins.py's matcher."""

    def __init__(self, region):
        import twins
        self.t = twins
        self.region = region
        self.idx = {}
        self.maps = {}

    def index(self, p):
        if p not in self.idx:
            self.idx[p] = self.t.Index(self.t.Program(p, self.region))
        return self.idx[p]

    def pair(self, p, q):
        if (p, q) not in self.maps:
            src, tgt = self.index(p), self.index(q)
            rows = self.t.match(src, tgt, 1.0)
            votes = self.t.address_map(src, tgt, rows)
            amap, _ = self.t.resolve(votes)
            direct = {r[0]: r[4] for r in rows
                      if r[3] in ("strict", "gp") and not r[6]}
            self.maps[(p, q)] = (amap, votes, direct)
        return self.maps[(p, q)]

    def of(self, p, addr, q):
        """(twin address in q, evidence) or (None, why)."""
        if addr not in self.index(p).fn:
            return None, "not a function start in the linked ELF"
        amap, votes, direct = self.pair(p, q)
        b = amap.get(addr)
        if b is None or b not in self.index(q).fn:
            return None, "no twin"
        same = direct.get(b) == addr
        calls = votes[addr][b]
        if not same and calls < 2:
            return None, f"weak ({calls} vote)"
        if not same and self.index(p).fn[addr][0] != self.index(q).fn[b][0]:
            # Calls agree but the code does not, and not even in length: often
            # a function splat merged with its neighbour. Not a safe name.
            return None, (f"0x{b:08X} by calls only, {self.index(q).fn[b][0]} bytes "
                          f"against {self.index(p).fn[addr][0]}")
        return b, ("same code" if same else "") + \
            (f"{', ' if same else ''}{calls} votes" if calls else "")


# ------------------------------------------------------------------ files

def own_files(program):
    if program == "main":
        files = glob.glob(os.path.join(REPO, "src", "*.c")) + \
            glob.glob(os.path.join(REPO, "include", "*.h"))
    else:
        files = glob.glob(os.path.join(REPO, "src", program, "**", "*.c"), recursive=True) + \
            glob.glob(os.path.join(REPO, "include", program, "*.h"))
    files.append(os.path.join(REPO, OWN_DOC[program]))
    return sorted(f for f in files if os.path.isfile(f))


def all_files():
    pats = ["src/**/*.c", "src/**/*.h", "include/**/*.h", "include/**/*.inc",
            "docs/*.md", "docs/matching/*.md", "README.md", "drafts/*.c", "drafts/*.md",
            "drafts/loop/*.c", "drafts/parked.txt", "drafts/tried.tsv"]
    out = set()
    for p in pats:
        out |= set(glob.glob(os.path.join(REPO, p), recursive=True))
    return sorted(f for f in out if os.path.isfile(f))


def draft_path(program, name, loop=False):
    """Where a function's draft lives: drafts/<name>.c (drafts/loop/ for the
    loop's closest candidate) for an address name, which is one program's;
    drafts/<name>.<program>.c for a real name, which can be a function in
    every program."""
    d = os.path.join(REPO, "drafts", "loop") if loop else os.path.join(REPO, "drafts")
    if ADDR_NAME.fullmatch(name):
        return os.path.join(d, name + ".c")
    return os.path.join(d, f"{name}.{program}.c")


def drafts_of(program, name):
    """The draft files a function has: the parked one, then the loop's."""
    return [p for p in (draft_path(program, name), draft_path(program, name, True))
            if os.path.exists(p)]


def sub_word(text, old, new):
    return re.sub(rf"(?<![\w$]){re.escape(old)}(?!\w)", new, text)


def unique_name(name, program, region):
    """Whether no other program uses the name (so it is safe in shared files)."""
    m = ADDR_NAME.fullmatch(name)
    for q in PROGRAMS:
        if q == program:
            continue
        if name in symbols(q, region) or name in elf_symbols(q, region):
            return False
    if m and name.startswith("func_"):
        a = int(m.group(1), 16)
        lo, hi = TEXT[program]
        return lo <= a < hi
    return bool(m)


# ------------------------------------------------------------------ edits

def image_range(program, region="usa"):
    """[start, end) of the program's image as its split config lays it out
    (the segment's vram, and the size the config's last line gives), or None."""
    try:
        text = open(os.path.join(REPO, "config", region, f"{program}.yaml")).read()
    except OSError:
        return None
    v = re.search(r"^\s+vram:\s*(0x[0-9A-Fa-f]+)", text, re.M)
    e = re.findall(r"^\s*-\s*\[(0x[0-9A-Fa-f]+)\]\s*$", text, re.M)
    if not v or not e:
        return None
    start = int(v.group(1), 16)
    return start, start + int(e[-1], 16)


def outside_image(program, addr, region="usa"):
    """Whether addr lies outside every segment of the program (a .bss object
    past the end of the image): splat cannot place such a symbol and stops
    with "Unable to determine a segment" """
    r = image_range(program, region)
    return r is not None and not r[0] <= addr < r[1]


def with_segment(comment, program, addr, region="usa"):
    """The `; // ...` tail of a symbol line, with `segment:<name>` added when
    the address is outside the image and the line does not say it already.
    Splat prints "Unable to determine a segment" for such a user symbol (an
    object of .bss past the end of the image) otherwise; the symbol still
    reaches the linker through undefined_syms_auto, as before. (`absolute:True`
    would silence it too, but takes the symbol out of that file and the link
    fails.)"""
    if "segment:" in comment or "absolute:" in comment \
            or not outside_image(program, addr, region):
        return comment
    body = comment.split("//", 1)[1].strip() if "//" in comment else ""
    return "; // " + (body + " " if body else "") + f"segment:{segment_name(program, region)}"


def segment_name(program, region="usa"):
    """The name of the program's one top-level segment in its split config."""
    try:
        text = open(os.path.join(REPO, "config", region, f"{program}.yaml")).read()
    except OSError:
        return program
    m = re.search(r"^segments:\s*\n\s*-\s*name:\s*(\S+)", text, re.M)
    return m.group(1) if m else program


def is_function(program, old, addr):
    """Whether a symbol is code: an address name says so (func_ against D_ and
    jtbl_), any other name by where the address is."""
    if old.startswith("func_"):
        return True
    if old.startswith(("D_", "jtbl_")):
        return False
    lo, hi = TEXT[program]
    return lo <= addr < hi


def new_line(program, old, new, addr, region="usa"):
    """The symbol file line for a symbol that had none. A function is
    `type:func`; a data symbol carries no type, as every data line of the
    files does."""
    tail = "; // type:func" if is_function(program, old, addr) else ";"
    return f"{new} = 0x{addr:08X}" + with_segment(tail, program, addr, region)


def edit_symfile(program, old, new, addr, region, dry):
    path = symfile(program, region)
    lines = open(path).read().split("\n")
    inside = False
    hits, moved = 0, []
    keep = []
    for line in lines:
        if line.startswith(BEGIN):
            inside = True
        elif line.startswith(END):
            inside = False
        m = SYMLINE.match(line)
        if m and m.group(2) == old and int(m.group(4), 16) == addr:
            line = m.group(1) + new + m.group(3) + m.group(4) + \
                with_segment(m.group(5), program, addr, region)
            hits += 1
            if inside:
                moved.append(line)
                continue
        keep.append(line)
    if not hits:
        moved.append(new_line(program, old, new, addr, region))
    if moved:
        keep = insert_section(keep, moved)
    if not dry:
        open(path, "w").write("\n".join(keep))
    return hits


def insert_section(lines, new):
    """Add lines to the rename section (above the twins block, else at the
    end), keeping it in address order."""
    if SECTION not in lines:
        at = next((i for i, l in enumerate(lines) if l.startswith(BEGIN)), None)
        block = [SECTION, ""]
        if at is None:
            while lines and lines[-1] == "":
                lines.pop()
            lines += ["", SECTION, ""]
        else:
            lines[at:at] = block
    s = lines.index(SECTION) + 1
    e = s
    while e < len(lines) and SYMLINE.match(lines[e]):
        e += 1
    body = lines[s:e] + new

    def key(l):
        return int(SYMLINE.match(l).group(4), 16)
    lines[s:e] = sorted(body, key=key)
    return lines


def edit_texts(program, old, new, region, dry, notes):
    shared_ok = unique_name(old, program, region)
    own = set(own_files(program))
    others = {f for q in PROGRAMS if q != program for f in own_files(q)}
    changed = []
    for path in all_files():
        rel = os.path.relpath(path, REPO)
        text = open(path).read()
        if rel in ("drafts/parked.txt", "drafts/tried.tsv"):
            col = "\t" if rel.endswith(".tsv") else None
            out = []
            for l in text.split("\n"):
                c = l.split(col) if col else l.split()
                if not l.startswith("#") and len(c) >= 3 and c[0] == program \
                        and c[2].strip() == old:
                    l = sub_word(l, old, new)
                out.append(l)
            nt = "\n".join(out)
        elif rel.startswith("drafts/") and rel.endswith(".c") and not shared_ok:
            continue        # a draft is by name; handled below for its program
        else:
            nt = sub_word(text, old, new)
            if nt != text and not shared_ok and path not in own:
                if path in others:
                    continue    # another program's own file: its own name
                notes.append(f"{rel}: mentions {old}, which other programs use too; "
                             "not changed, edit by hand")
                continue
        if nt != text:
            changed.append(rel)
            if not dry:
                open(path, "w").write(nt)
    for path in drafts_of(program, old):
        dst = draft_path(program, new, os.path.basename(os.path.dirname(path)) == "loop")
        rel = os.path.relpath(path, REPO)
        if os.path.exists(dst):
            notes.append(f"{rel}: {os.path.relpath(dst, REPO)} exists; left as it is")
            continue
        if not shared_ok and not dry:
            open(path, "w").write(sub_word(open(path).read(), old, new))
        changed.append(f"{rel} -> {os.path.relpath(dst, REPO)}")
        if not dry:
            os.rename(path, dst)
    allow = os.path.join(REPO, "config", "tags_allow.txt")
    if os.path.isfile(allow):
        text = open(allow).read()
        out = []
        for l in text.split("\n"):
            pat = l.split(":", 1)[0]
            if not l.startswith("#") and ":" in l and (shared_ok or any(
                    fnmatch.fnmatch(os.path.relpath(f, REPO), pat) for f in own)):
                l = sub_word(l, old, new)
            out.append(l)
        nt = "\n".join(out)
        if nt != text:
            changed.append(os.path.relpath(allow, REPO))
            if not dry:
                open(allow, "w").write(nt)
    for y in sorted(glob.glob(os.path.join(REPO, "config", region, "*.yaml"))):
        text = open(y).read()
        if not re.search(rf"\b{re.escape(old)}\b", text):
            continue
        rel = os.path.relpath(y, REPO)
        if not shared_ok and os.path.basename(y) != f"{program}.yaml":
            notes.append(f"{rel}: a comment names {old}, which other programs "
                         "use too; not changed, edit by hand")
            continue
        out, kept = [], False
        for l in text.split("\n"):
            i = l.find("#") if "#" in l else len(l)
            if re.search(rf"\b{re.escape(old)}\b", l[:i]):
                kept = True     # outside a comment: a split setting
            l = l[:i] + sub_word(l[i:], old, new)
            out.append(l)
        if kept:
            notes.append(f"{rel}: names {old} outside a comment; that is left "
                         "as it is")
        nt = "\n".join(out)
        if nt != text:
            changed.append(rel)
            if not dry:
                open(y, "w").write(nt)
    return changed


# ------------------------------------------------------------------ main

def read_table(path):
    out = []
    for n, line in enumerate(open(path), 1):
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        t = line.split()
        if len(t) != 3 or t[0] not in PROGRAMS:
            sys.exit(f"{path}:{n}: want `program old new`, got {line!r}")
        out.append(tuple(t))
    return out


def plan(entries, region, use_twins, allow_builtin):
    """[(program, old, new, addr, why)] with the twins added, or exit."""
    tw = Twins(region) if use_twins else None
    names = {p: symbols(p, region) for p in PROGRAMS}
    elfs = {p: elf_symbols(p, region) for p in PROGRAMS}
    out, errors, notes = [], [], []
    taken = {}      # (program, new) -> addr
    queue = [(p, o, n, None) for p, o, n in entries]
    done = set()
    while queue:
        p, old, new, why = queue.pop(0)
        if (p, old) in done:
            continue
        done.add((p, old))
        if not re.fullmatch(r"[A-Za-z_]\w*", new):
            errors.append(f"{p} {old}: {new!r} is not a C identifier")
            continue
        if new in BUILTINS and not allow_builtin:
            errors.append(f"{p} {old} -> {new}: a GCC 2.7.2 built-in name; a call by it "
                          "can compile differently (--allow-builtin after testing)")
            continue
        addr = lookup(p, old, region)
        if addr is None:
            addr = elfs[p].get(old)
        if addr is None:
            errors.append(f"{p}: no symbol {old}")
            continue
        if old == new:
            continue
        other = names[p].get(new, elfs[p].get(new))
        if other is not None and other != addr:
            errors.append(f"{p}: {new} already names 0x{other:08X} (not 0x{addr:08X})")
            continue
        if taken.get((p, new), addr) != addr:
            errors.append(f"{p}: {new} given to both 0x{taken[(p, new)]:08X} and 0x{addr:08X}")
            continue
        taken[(p, new)] = addr
        out.append((p, old, new, addr, why))
        if not tw:
            continue
        for q in PROGRAMS:
            if q == p or any(e[0] == q and e[3] is not None and e[2] == new for e in out):
                continue
            b, ev = tw.of(p, addr, q)
            if b is None:
                if ev.startswith("0x"):
                    notes.append(f"{q}: twin of {p} {new} at {ev}; not named")
                continue
            cur = next((n for n, a in names[q].items() if a == b), None) or \
                next((n for n, a in elfs[q].items() if a == b), None) or f"func_{b:08X}"
            if cur == new:
                continue
            if not ADDR_NAME.fullmatch(cur):
                notes.append(f"{q} 0x{b:08X}: twin of {p} {new}, already named {cur}; left")
                continue
            queue.append((q, cur, new, f"twin of {p} 0x{addr:08X} ({ev})"))
    return out, errors, notes


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("args", nargs="*", metavar="program old new")
    ap.add_argument("--table", help="file of `program old new` lines")
    ap.add_argument("--region", default="usa")
    ap.add_argument("--no-twins", action="store_true", help="do not carry to the twins")
    ap.add_argument("--allow-builtin", action="store_true")
    ap.add_argument("--dry-run", action="store_true", help="show what would change")
    ap.add_argument("--split", action="store_true", help="run make split and make afterwards")
    a = ap.parse_args()
    entries = read_table(a.table) if a.table else []
    if a.args:
        if len(a.args) != 3 or a.args[0] not in PROGRAMS:
            ap.error("want: program old new")
        entries.append(tuple(a.args))
    if not entries:
        ap.error("nothing to rename")

    todo, errors, notes = plan(entries, a.region, not a.no_twins, a.allow_builtin)
    for e in errors:
        print(f"refused  {e}")
    if errors:
        sys.exit("nothing renamed")
    for p, old, new, addr, why in todo:
        edit_symfile(p, old, new, addr, a.region, a.dry_run)
        changed = edit_texts(p, old, new, a.region, a.dry_run, notes)
        print(f"{p:<6} 0x{addr:08X} {old:<16} -> {new:<20} {len(changed)} files"
              + (f"  [{why}]" if why else ""))
    for n in dict.fromkeys(notes):
        print(f"  note  {n}")
    if a.dry_run:
        print("dry run: nothing written")
        return 0
    if a.split:
        for cmd in (["make", "split"], ["make"]):
            r = subprocess.run(cmd, cwd=REPO, capture_output=True, text=True)
            out = r.stdout + r.stderr
            if r.returncode:
                print(out[-2000:])
                sys.exit(f"{' '.join(cmd)} failed")
        last = [l for l in out.split("\n") if "byte-identical" in l or "differ" in l]
        print("\n".join(last) or out.strip().split("\n")[-1])
    else:
        print("now run `make split` (the assembly files are named after the "
              "symbols), then make")
    return 0


if __name__ == "__main__":
    import _venv
    _venv.reexec()
    sys.exit(main())
