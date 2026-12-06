#!/usr/bin/env python3
"""Functions the compiler expanded in place: evidence that two functions
share a translation unit.

    tools/analysis/inlines.py [program] [--all] [--ratio R] [--min N]

At -O2 this compiler expands a call in place only when the callee was
declared `inline` and defined earlier in the same translation unit. A
function declared `inline` without `static` also keeps a standing copy, and
when every use was expanded nothing calls that copy. So a function that
nothing calls, whose body turns up inside a later function, puts the two in
one object, and every function between them with it.

Lists the functions nothing calls (no jal, no address taken in code, no
pointer in the image outside code), and for each the later functions that
hold its body, with the unit of each (config/<reference>/<program>.yaml). --all
looks for the body of every function, called or not: a function with
callers elsewhere can be inline in its own unit too, but two functions
written alike also show up, so read the code before using a row.

The match is a guess to be checked by the build: declare the function
`inline` in the file of the function that holds its body, call it there,
and the image must not change. The body is compared as a bag of instruction
shapes (operation and immediate, registers ignored, frame and moves
dropped) against a sliding window of the host, since the expansion is
rescheduled and its registers renamed. Needs only `make` to have run.
"""
import argparse, bisect, collections, os, re, struct, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

SP, GP = 29, 28


def shape(words):
    """The instruction shapes of a function body, in order: registers are
    left out, as are nops, the return, register moves and everything that
    only builds or uses the frame."""
    out = []
    for x in words:
        op, rs, rt, imm = x >> 26, (x >> 21) & 31, (x >> 16) & 31, x & 0xFFFF
        if x == 0:
            continue
        if op == 0:
            fu = x & 0x3F
            if fu == 8:                                 # jr
                continue
            if fu in (0x21, 0x25) and (rt == 0 or rs == 0):   # move
                continue
            if fu in (0, 2, 3):
                out.append(("shift", fu, (x >> 6) & 31))
            else:
                out.append(("r", fu))
        elif rs == SP or (op == 9 and rt == SP):
            continue
        elif op == 3:
            out.append(("jal", x & 0x3FFFFFF))
        elif op == 2:
            out.append(("j",))
        elif op in (1, 4, 5, 6, 7):
            out.append(("b", op, rt if op == 1 else 0))
        else:
            out.append(("i", op, imm, rs == GP))
    return out


def held(body, host, slack=1.6, pad=6):
    """How much of `body` (a list of shapes) the best window of `host`
    holds, from 0 to 1."""
    n = len(body)
    if n == 0 or len(host) < n:
        return 0.0
    want = collections.Counter(body)
    w = min(len(host), int(n * slack) + pad)
    win = collections.Counter(host[:w])
    score = lambda: sum(min(c, win[t]) for t, c in want.items())
    best = score()
    for i in range(w, len(host)):
        win[host[i]] += 1
        win[host[i - w]] -= 1
        if host[i] in want or host[i - w] in want:
            best = max(best, score())
    return best / n


def callers(funcs, words_of, image, load):
    """callee -> set of callers: jal or j to a function start, or its
    address built with lui and addiu/ori; a pointer to it in the image
    outside the functions counts as the caller None."""
    out = collections.defaultdict(set)
    spans = sorted((a, a + s) for a, s in funcs.items())
    for f in funcs:
        hi = {}
        for x in words_of(f):
            op, rs, rt, imm = x >> 26, (x >> 21) & 31, (x >> 16) & 31, x & 0xFFFF
            if op in (2, 3):
                t = (f & 0xF0000000) | ((x & 0x3FFFFFF) << 2)
                if t in funcs and t != f:
                    out[t].add(f)
            elif op == 0x0F:
                hi[rt] = imm << 16
            elif op in (9, 0x0D) and rs in hi:
                t = (hi[rs] + (imm - 0x10000 if op == 9 and imm & 0x8000 else imm)) & 0xFFFFFFFF
                if t in funcs and t != f:
                    out[t].add(f)
    starts = [a for a, _ in spans]
    for off in range(0, len(image) - 3, 4):
        a = load + off
        i = bisect.bisect_right(starts, a) - 1
        if i >= 0 and a < spans[i][1]:
            continue
        v = struct.unpack_from("<I", image, off)[0]
        if v in funcs:
            out[v].add(None)
    return out


def expansions(shapes, only=None, ratio=0.9, least=6, most=150):
    """(function, host, share) for each later function that holds the body
    of an earlier one; `only` limits the earlier ones."""
    order = sorted(shapes)
    for f in order:
        if only is not None and f not in only:
            continue
        body = shapes[f]
        if not least <= len(body) <= most:
            continue
        for g in order:
            if g > f:
                r = held(body, shapes[g])
                if r >= ratio:
                    yield f, g, r


def units(program, repo):
    """[(start address, stem, between)] of the program's C units."""
    import twins
    load = twins.PROGRAMS[program][0]
    out = []
    path = os.path.join(repo, "config", twins.P.reference, "%s.yaml" % program)
    for line in open(path):
        m = re.match(r"\s*- \[0x([0-9A-Fa-f]+), c, (\w+)\]\s*(#\s*between)?", line)
        if m:
            out.append((load + int(m.group(1), 16), m.group(2), bool(m.group(3))))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("program", nargs="?", help="default: the project's default_program")
    ap.add_argument("--all", action="store_true", help="look for every function's body, not only the uncalled")
    ap.add_argument("--ratio", type=float, default=0.9, help="share of the body a host must hold (0.9)")
    ap.add_argument("--min", type=int, default=6, help="smallest body, in instruction shapes (6)")
    a = ap.parse_args()
    import twins
    a.program = a.program or twins.P.default_program
    p = twins.Program(a.program, twins.P.reference)
    us = units(a.program, twins.REPO)
    starts = [u[0] for u in us]
    funcs = {f: s for f, (s, _) in p.funcs.items() if us and f >= starts[0]}
    unit_of = lambda f: us[bisect.bisect_right(starts, f) - 1][1]
    words_of = lambda f: p.words(f, funcs[f])
    cl = callers(funcs, words_of, p.image, p.load)
    shapes = {f: shape(words_of(f)) for f in funcs}
    free = {f for f in funcs if not cl.get(f)}
    hosts = collections.defaultdict(list)
    for f, g, r in expansions(shapes, None if a.all else free, a.ratio, a.min):
        hosts[f].append((g, r))
    for f in sorted(funcs):
        if f not in hosts and (a.all or f not in free):
            continue
        print("%08X %-28s %-14s %3d shapes%s" % (
            f, p.funcs[f][1], unit_of(f), len(shapes[f]), "" if f in free else "  (has callers)"))
        for g, r in hosts.get(f, ()):
            print("    in %08X %-28s %-14s %3d%%%s" % (
                g, p.funcs[g][1], unit_of(g), int(100 * r),
                "" if unit_of(g) == unit_of(f) else "  other unit"))


if __name__ == "__main__":
    main()
