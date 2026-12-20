#!/usr/bin/env python3
"""Compile a candidate with cc1's RTL dumps and print the parts that explain a
register or scheduling difference (docs/matching/README.md,
"The method").

    tools/ccdump.py cand.c [-p <program>] [-G 8] [--warnings] [--wide] <command> ...   (-p: the program, as in trycc.py)

    tools/ccdump.py cand.c [-G 8] rank          local-alloc order (estimated, by quantity), then
                                                global-alloc order, one pseudo per line
    tools/ccdump.py cand.c [-G 8] order         insn order before and after sched1 (wrapped at
                                                160 columns; --wide: one line each)
    tools/ccdump.py cand.c [-G 8] loop          loop.c's decisions (hoists, bivs, givs)
    tools/ccdump.py cand.c [-G 8] insns PASS [N]  first N insns of a dump, one per line
                                                (PASS: jump cse loop cse2 flow combine sched
                                                 lreg greg sched2 jump2 dbr rtl)
    tools/ccdump.py cand.c [-G 8] sched [TEXT]  sched1's own log: ready lists, priorities,
                                                stalls (lines containing TEXT only)
    tools/ccdump.py cand.c [-G 8] sched2 [TEXT] the same for the second scheduling pass
    tools/ccdump.py cand.c [-G 8] raw LETTER [N]  the dump cc1 -dLETTER writes, as it is
                                                (first N lines)
    tools/ccdump.py cand.c [-G 8] conflicts N.. what pseudo N is, where it lives and what
                                                it conflicts with (2..31 are hard registers)
    tools/ccdump.py cand.c [-G 8] keep DIR      leave every dump in DIR

Subcommands (dumps are of cc1 on cand.c: the project file's compiler, `[build]
compiler`, with the cpp defines it implies and its cc1_flags; -G sets the
small-data limit):

  rank       The two allocators' orders, in two lists. First local-alloc's
             (docs/matching/local-alloc.md), ESTIMATED: local-alloc ranks quantities
             (pseudos tied by copies share one: refs add up, span is the union), and
             the .lreg dump records neither the quantities nor the order registers were
             taken in. So the quantities are rebuilt from the dump's insns (a copy whose
             source dies there ties two block-local pseudos) and the span recounted in
             the dump's insn order; priority floor_log2(refs)*refs/span*10000 per
             quantity, marked "est." in the output; the registers are the real ones.
             Ties from in-place operands are not seen. Then global-alloc's (global-alloc.md): pseudos
             across blocks in the order it takes them: refs (weighted by loop
             depth), live length, priority floor_log2(refs)*refs/life*10000. Each
             line ends with the hard register it got. Use the first list when two
             short values share v0/v1/a0 in a block, the second when two values
             hold each other's t/s registers across a loop or call: the one
             earlier wins the register. Local pseudos all come before the globals.
             A row marked `x2` is a pseudo set once to a constant (the set insn
             carries a REG_EQUIV note): local-alloc doubled its life, so the life
             and priority shown for it are the doubled ones (global-alloc.md).
             Found from the .lreg insns, so it is exact for a direct `(set (reg N)
             (const..))` and does not see a set inside a PARALLEL.
             tools/ccdump.py cand.c -G 8 rank
  order      The insn uids (the numbers in the other dumps) after combine and
             after sched1, to see what the scheduler moved. Each list is wrapped
             at 160 columns (continuation lines are indented); --wide prints
             each as one line.
             tools/ccdump.py cand.c order
  loop       loop.c's decisions only: loops found, hoisted invariants, basic
             and general induction variables, what it could not move.
             tools/ccdump.py cand.c -G 8 loop
  insns      The first N insns of one pass's dump, one per line (kind letter,
             uid, pattern), with the dependences the scheduler recorded as
             <t/a/o uid> and the loop notes. PASS is jump, cse, loop, cse2,
             flow, combine, sched, lreg, greg, sched2, jump2, dbr or rtl. N counts
             insns (loop notes shown between them are not counted); 0 prints none.
             tools/ccdump.py cand.c -G 8 insns sched 60
  keep       Writes every dump to DIR (t.i.jump .cse .loop .cse2 .flow
             .combine .sched .lreg .greg .sched2 .jump2 .dbr .rtl) and keeps
             them, for reading by hand.
             tools/ccdump.py cand.c keep /tmp/dumps
  sched      sched1's own log: ready lists, priorities and stalls, the lines
             beginning ";;"; with TEXT, only those containing it. Priorities are
             printed as `17 (0x11)` everywhere (cc1 prints decimal in the
             `insn[N]: priority =` lines and hex in the ready lists).
             tools/ccdump.py cand.c sched "insn 42"
  sched2     The same for sched2, the pass after reload (`cc1 -dR`, .sched2),
             which only reorders hard-register code.
             tools/ccdump.py cand.c -G 8 sched2 "launching"
  raw        One dump file unchanged (first N lines), by cc1's -d letter:
             j jump, s cse, L loop, t cse2, f flow, c combine, S sched,
             l lreg, g greg, R sched2, J jump2, d dbr, r rtl (every pass
             this cc1 can dump). Any other
             letter is tried as it is, and every file it writes is printed.
             tools/ccdump.py cand.c -G 8 raw J 80
  conflicts  For each pseudo number given: the hard register it got, its refs,
             live length and priority, how often it is used (lreg), what it
             conflicts with (each pseudo with the register it got) and prefers
             (greg). Numbers 2..31 are the hard registers themselves, so
             `conflicts 16` lists what is held in s0 and what is live with it.
             tools/ccdump.py cand.c -G 8 conflicts 95 96

Dumps are written to a temporary directory and removed, except by keep. The
header warnings ("useless keyword or type name in empty declaration",
"conflicting types for built-in function") are not shown unless --warnings;
errors are always shown.
"""
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import project  # noqa: E402
TC = project.load().toolchain()     # the project file's [build] compiler
CPP_DEFINES = list(project.load().cpp_defines)
CPP_FLAGS = list(project.load().cpp_flags)
REGS = ("zero at v0 v1 a0 a1 a2 a3 t0 t1 t2 t3 t4 t5 t6 t7 s0 s1 s2 s3 s4 s5 "
        "s6 s7 t8 t9 k0 k1 gp sp fp ra").split()
# cc1 -d letter -> dump file suffix, for every pass this cc1 can dump.
PASSES = {"j": "jump", "s": "cse", "L": "loop", "t": "cse2", "f": "flow",
          "c": "combine", "S": "sched", "l": "lreg", "g": "greg", "R": "sched2",
          "J": "jump2", "d": "dbr", "r": "rtl"}
FLAGS = ["-d" + k for k in PASSES]
PROGRAMS = project.load().program_names()
CC1_FLAGS = list(project.load().cc1_flags)
INSN = re.compile(r"^\((insn|call_insn|jump_insn|code_label|note) (\d+) \d+ \d+ (.*?)"
                  r"(?=^\((?:insn|call_insn|jump_insn|code_label|note|barrier) |\Z)",
                  re.M | re.S)


NOISE = ("useless keyword or type name in empty declaration",
         "conflicting types for built-in function")
SHOW_WARNINGS = False


def filter_warnings(text, show=False):
    """cc1/cpp stderr without the header warnings in NOISE (and the `In file
    included from` context lines that introduce them); real errors stay."""
    if show:
        return text
    out, ctx = [], []
    for line in text.splitlines(keepends=True):
        if line.startswith(("In file included from", "                 from")):
            ctx.append(line)
            continue
        if not any(n in line for n in NOISE):
            out += ctx + [line]
        ctx = []
    return "".join(out + ctx)


def failure_message(cmd, r):
    import trycc
    return trycc.failure_message([os.path.basename(cmd[0])], r)


def run_quiet(cmd, **kw):
    """Run a compiler step; its stderr is shown without the header warnings
    (unless --warnings), and in full when the step fails."""
    r = subprocess.run(cmd, capture_output=True, text=True, errors="replace", **kw)
    err = filter_warnings(r.stderr, SHOW_WARNINGS)
    if r.returncode != 0:
        sys.stderr.write(r.stdout + r.stderr)
        sys.exit(failure_message(cmd, r))
    if err.strip():
        sys.stderr.write(err)


def compile_dumps(src, g, out, flags=FLAGS):
    i = os.path.join(out, "t.i")
    run_quiet([os.path.join(TC, "cpp")] + CPP_FLAGS + CPP_DEFINES
              + ["-I" + os.path.join(REPO, project.load().include_root), src, i])
    run_quiet([os.path.join(TC, "cc1"), "-quiet"] + CC1_FLAGS + ["-G" + g] + flags
              + ["t.i", "-o", "t.s"], cwd=out)


def read(out, ext):
    return open(os.path.join(out, "t.i." + ext), errors="replace").read()


def reg_name(h):
    return REGS[h] if 0 <= h < 32 else f"r{h}"


def pseudo_info(out):
    """Per pseudo from lreg/greg: refs, live length, block (None: global),
    calls crossed, and the hard register it ended in (None: none/spilled)."""
    lreg, greg = read(out, "lreg"), read(out, "greg")
    info = {}
    for m in re.finditer(r"^Register (\d+) used (\d+) times across (\d+) insns"
                         r"(?: in block (\d+))?(?:; crosses (\d+) calls?)?", lreg, re.M):
        n, refs, life, blk, calls = m.groups()
        info[int(n)] = dict(refs=int(refs), life=int(life) or 1,
                            block=int(blk) if blk else None, calls=int(calls or 0))
    local_reg = {int(a): int(b) for a, b in re.findall(r"^;; Register (\d+) in (\d+)\.", lreg, re.M)}
    final = {}
    d = greg.find(";; Register dispositions")
    if d >= 0:
        final = {int(a): int(b) for a, b in re.findall(r"(\d+) in (\d+)", greg[d:greg.index("\n\n", d)])}
    for n, v in info.items():
        v["reg"] = final.get(n, local_reg.get(n))
        v["pri"] = int(math.floor(math.log2(v["refs"])) * v["refs"] / v["life"] * 10000) if v["refs"] else 0
    return info, greg


def quantities(out, info):
    """Estimate local-alloc's quantities from the lreg dump.

    The dump does not say how local-alloc grouped the pseudos or in which order
    it took them (`;; Register N in R.` lines are in register-number order, and
    the "across N insns" is flow's length, not local-alloc's span). So this
    rebuilds both from the insns the dump holds:
      * pseudos tied: a `(set (reg A) (reg B))` between block-local pseudos of
        one block where B dies in that insn (REG_DEAD) makes A and B one
        quantity (what combine_regs does for a plain copy; ties it makes for
        in-place operands of other insns are not seen);
      * span: first to last insn that mentions any member, counted in the
        insns of the dump (which is in sched1's order), not flow's length.
    Returns {block: [(members, refs, span, pri)]} sorted as local-alloc would
    take them if the estimate is right: priority descending, then the lowest
    pseudo number (the one born first)."""
    lreg = read(out, "lreg")
    insn = [(m.group(1), m.group(3)) for m in INSN.finditer(lreg)
            if m.group(1) in ("insn", "call_insn", "jump_insn")]
    local = {n for n, v in info.items() if v["block"] is not None}
    parent = {n: n for n in local}

    def find(n):
        while parent[n] != n:
            parent[n] = parent[parent[n]]
            n = parent[n]
        return n
    reg = r"\(reg[/\w]*:\w+ (\d+)\)"
    pos = {n: [] for n in local}
    for i, (_, body) in enumerate(insn):
        for n in {int(x) for x in re.findall(reg, body)} & local:
            pos[n].append(i)
        m = re.match(r"\(set\s+" + reg + r"\s+" + reg + r"\)", body)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            if a in local and b in local and a != b and info[a]["block"] == info[b]["block"] \
                    and re.search(r"REG_DEAD \(reg[/\w]*:\w+ %d\)" % b, body):
                parent[find(b)] = find(a)
    groups = {}
    for n in local:
        groups.setdefault(find(n), []).append(n)
    res = {}
    for members in groups.values():
        members.sort()
        refs = sum(info[n]["refs"] for n in members)
        allpos = [i for n in members for i in pos[n]]
        span = max(max(allpos) - min(allpos), 1) if allpos else 1
        pri = int(math.floor(math.log2(refs)) * refs / span * 10000) if refs else 0
        res.setdefault(info[members[0]]["block"], []).append((members, refs, span, pri))
    for blk in res:
        res[blk].sort(key=lambda q: (-q[3], q[0][0]))
    return res


def equiv_constants(out):
    """Pseudos set exactly once, by an insn that carries a REG_EQUIV note for a
    constant (the .lreg insns): local-alloc doubles the life of these."""
    sets, eq = {}, set()
    for m in INSN.finditer(read(out, "lreg")):
        if m.group(1) not in ("insn", "call_insn", "jump_insn"):
            continue
        body = m.group(3)
        d = re.match(r"\(set\s+\(reg[/\w]*:\w+ (\d+)\)", body)
        if d:
            n = int(d.group(1))
            sets[n] = sets.get(n, 0) + 1
            if re.search(r"REG_EQUIV \((?:const_int|const_double|symbol_ref|const|label_ref)\b", body):
                eq.add(n)
    return {n for n in eq if sets[n] == 1}


def rank(out):
    info, greg = pseudo_info(out)
    x2 = equiv_constants(out)
    order = re.search(r";; \d+ regs to allocate: (.*)", greg)
    print("== local-alloc order, ESTIMATED (pseudos that live in one block; taken first, block by block)")
    print("   The dump does not record local-alloc's quantities or the order it took them in,")
    print("   so this is rebuilt (est.): pseudos joined by a copy whose source dies there are")
    print("   one quantity (refs add up, span is the union) and the span is counted in insns of")
    print("   the lreg dump (sched1's order), not flow's 'across N insns' (shown as flow).")
    print("   priority = floor_log2(refs) * refs / span * 10000, highest first, ties to the")
    print("   lowest pseudo; each takes the lowest free register. Ties made by other insns")
    print("   (in-place operands) are not seen, so a row can still be short of refs; the")
    print("   registers shown are the real ones.")
    print("block  pseudos   refs  span  priority(est.)  flow  reg    calls")
    left = {int(x) for x in order.group(1).split()} if order else set()
    for blk, qs in sorted(quantities(out, info).items()):
        for members, refs, span, pri in qs:
            regs = sorted({reg_name(info[n]["reg"]) if info[n]["reg"] is not None else "-" for n in members})
            flow = "+".join(str(info[n]["life"]) for n in members)
            calls = max(info[n]["calls"] for n in members)
            note = "  (not placed by local-alloc: global-alloc takes it)" if left & set(members) else ""
            if x2 & set(members):
                note += "  x2: set once to a constant, life doubled"
            print(f"{blk:5}  {'+'.join(map(str, members)):<8} {refs:5} {span:5} {pri:10}  {flow:>8}  "
                  f"{'/'.join(regs):<5}  {calls:3}{note}")
    print()
    print("== global-alloc order (pseudos that live across blocks; taken after all the above)")
    print("   priority = floor_log2(refs) * refs / life * 10000; refs weighted by loop depth,")
    print("   life = insns the pseudo is live across; highest first, ties to the lower number.")
    print("pseudo  refs  life  priority  reg")
    for r in (int(x) for x in order.group(1).split()) if order else ():
        v = info.get(r, dict(refs=0, life=1, pri=0, reg=None))
        h = v["reg"]
        print(f"{r:6} {v['refs']:5} {v['life']:5} {v['pri']:9}  {reg_name(h) if h is not None else '-'}"
              + ("  x2: set once to a constant, life doubled" if r in x2 else ""))


def insns(text, limit=None):
    """Print the first `limit` insns of a dump (all when None; none when 0).
    Loop notes between them are shown but not counted."""
    k = 0
    if limit == 0:
        return
    for m in INSN.finditer(text):
        kind, uid, body = m.groups()
        if kind == "note":
            if "LOOP" in body:
                print("  note", uid, body.split('"')[-1].strip(" )\n"))
            continue
        body = " ".join(body.split())
        deps = re.findall(r"insn_list(?::REG_DEP_(\w+))? (\d+)",
                          re.sub(r"\(expr_list.*", "", body))
        body = re.sub(r" -?\d+ \{[^}]*\}.*| -1 \(.*|\(expr_list.*", "", body)
        dep = " <" + ",".join(d[0][:1] + d[1] for d in deps) + ">" if deps else ""
        print(kind[0], uid, body[:120] + dep)
        k += 1
        if limit is not None and k >= limit:
            break


WIDTH = 160


def order(out, wide=False):
    import textwrap
    for ext in ("combine", "sched"):
        uids = [m.group(2) for m in INSN.finditer(read(out, ext)) if m.group(1) != "note"]
        line = ext + ": " + " ".join(uids)
        if wide or len(line) <= WIDTH:
            print(line)
        else:
            print(textwrap.fill(line, WIDTH, subsequent_indent=" " * (len(ext) + 2),
                                break_long_words=False))


def both(m):
    n = int(m.group(1), 16)
    return f"{n} (0x{n:x})"


def sched(out, text=None, ext="sched"):
    """The scheduler's log. Priorities are decimal in the `insn[N]: priority =`
    lines and hex in the ready lists; both are printed as `17 (0x11)`, and a
    ready-list entry as `uid [17 (0x11)]`."""
    for line in read(out, ext).splitlines():
        if line.startswith(";;") and (text is None or text in line):
            line = re.sub(r"(priority =\s+)(-?\d+)",
                          lambda m: f"{m.group(1)}{int(m.group(2))} (0x{int(m.group(2)) & 0xFFFFFFFF:x})", line)
            if line.startswith(";; ready list at"):
                line = re.sub(r"\((-?[0-9a-f]+)\)", lambda m: "[" + both(m) + "]", line)
            print(line[:240])


def conflicts(out, pseudos):
    """Per pseudo: the hard register it got, refs / live length / priority, and
    the pseudos and hard registers it conflicts with, each with its own register."""
    info, greg = pseudo_info(out)
    lreg = read(out, "lreg")

    def hr(n):
        if n < 32:
            return REGS[n]
        v = info.get(n)
        return reg_name(v["reg"]) if v and v["reg"] is not None else "-"

    def label(n):
        return f"{n}({REGS[n]})" if n < 32 else f"{n}({hr(n)})"
    for n in (int(x) for x in pseudos):
        print(f"== {n}" + (f" = hard register {REGS[n]}" if n < 32 else ""))
        v = info.get(n)
        if v:
            where = f"block {v['block']} (local-alloc)" if v["block"] is not None else "several blocks (global-alloc)"
            print(f"   got {hr(n)}; refs {v['refs']}, live length {v['life']}, priority "
                  f"{v['pri']} = floor_log2({v['refs']}) * {v['refs']} / {v['life']} * 10000; "
                  f"{where}; crosses {v['calls']} call(s)")
        for text, pat in ((lreg, r"^Register %s used .*$"),):
            for m in re.finditer(pat % n, text, re.M):
                print("   lreg:", m.group(0)[:300])
        for m in re.finditer(r"^;; %s conflicts: (.*)$" % n, greg, re.M):
            ids = [int(x) for x in m.group(1).split() if x != str(n)]
            print("   conflicts with:", " ".join(label(x) for x in ids) or "(nothing)")
        for m in re.finditer(r"^;; %s preferences: (.*)$" % n, greg, re.M):
            print("   preferences:", " ".join(
                (f"{x}({REGS[int(x)]})" if int(x) < 32 else x) for x in m.group(1).split()))
        if n < 32:
            holds = [m for m, w in sorted(info.items()) if w["reg"] == n]
            print("   holds:", " ".join(map(str, holds)) or "(no pseudo)")
            for m in re.finditer(r"^;; (\d+) conflicts: (.*)$", greg, re.M):
                if str(n) in m.group(2).split() and int(m.group(1)) != n:
                    print(f"   live with it: {label(int(m.group(1)))}")
        if n >= 32 and not re.search(r"^;; %s conflicts" % n, greg, re.M):
            print("   (no greg conflict line: local-alloc placed it, or it is not allocated)")


def raw(src, g, letter, limit=None):
    """The dump cc1 -d<letter> writes, whole. A letter of PASSES is known; any
    other is compiled by itself and every dump file it makes is printed."""
    out = tempfile.mkdtemp(prefix="ccdump")
    try:
        compile_dumps(src, g, out, ["-d" + letter])
        files = sorted(f for f in os.listdir(out) if f.startswith("t.i."))
        if not files:
            sys.exit(f"cc1 -d{letter} wrote no dump file (letters: {' '.join(PASSES)})")
        for f in files:
            if len(files) > 1:
                print("==", f)
            lines = open(os.path.join(out, f), errors="replace").read().splitlines()
            print("\n".join(lines[:limit] if limit else lines))
    finally:
        shutil.rmtree(out, ignore_errors=True)


def main():
    if sys.argv[1:] in (["-h"], ["--help"]):
        print(__doc__)
        return 0
    a = sys.argv[1:]
    g = "0"
    for opt in ("-p", "--program"):
        if opt in a:
            k = a.index(opt)
            if k + 1 >= len(a) or a[k + 1] not in PROGRAMS:
                sys.exit(f"{opt} takes one of {' '.join(PROGRAMS)}")
            del a[k:k + 2]       # the programs share one cpp/cc1 command line
    global SHOW_WARNINGS
    wide = "--wide" in a
    if wide:
        a.remove("--wide")
    if "--warnings" in a:
        a.remove("--warnings")
        SHOW_WARNINGS = True
    if "-G" in a:
        k = a.index("-G")
        g = a[k + 1]
        del a[k:k + 2]
    if len(a) < 2:
        sys.exit(__doc__)
    src, what = os.path.abspath(a[0]), a[1]
    if what == "raw":
        if len(a) < 3:
            sys.exit(__doc__)
        raw(src, g, a[2], int(a[3]) if len(a) > 3 else None)
        return
    if what == "keep":
        out = os.path.abspath(a[2])
        os.makedirs(out, exist_ok=True)
        compile_dumps(src, g, out)
        print(out)
        return
    out = tempfile.mkdtemp(prefix="ccdump")
    try:
        compile_dumps(src, g, out)
        if what == "rank":
            rank(out)
        elif what == "order":
            order(out, wide)
        elif what == "loop":
            for line in read(out, "loop").splitlines():
                if line.startswith(("Loop ", "Insn ", "Reg ", "Biv ", "giv ", "biv ",
                                    "Cannot", "Final", "Continue")) or " giv " in line:
                    print(line[:160])
        elif what in ("sched", "sched2"):
            sched(out, a[2] if len(a) > 2 else None, what)
        elif what == "conflicts":
            conflicts(out, a[2:])
        elif what == "insns":
            if len(a) < 3 or a[2] not in PASSES.values():
                sys.exit("insns takes a PASS: " + " ".join(PASSES.values()))
            if len(a) > 3 and not re.fullmatch(r"\d+", a[3]):
                sys.exit(f"insns PASS [N]: N is the number of insns to print, not {a[3]!r}")
            insns(read(out, a[2]), int(a[3]) if len(a) > 3 else None)
        else:
            sys.exit(__doc__)
    finally:
        shutil.rmtree(out, ignore_errors=True)


if __name__ == "__main__":
    import _venv
    _venv.reexec()
    main()
