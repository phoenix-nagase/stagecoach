#!/usr/bin/env python3
"""Convert functions whose assembly matches an unambiguous C idiom.

This handles only the shapes where the C is not a judgement call: a bare global
read, a bare global write, a store of a constant. Anything with control flow,
arithmetic or a call is left alone, because guessing there produces plausible C
that does not match and is worse than no C at all.

    tools/idioms.py            # list what it would convert
    tools/idioms.py --apply    # write it, then run `make` to verify

Every conversion is still proved by the build: if the bytes move, it was wrong.
"""
import argparse
import glob
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import project  # noqa: E402
import decls  # noqa: E402

P = project.load()
BOOT = P.boot

BOLD, DIM, GREEN, YELLOW, RESET = (
    "\033[1m", "\033[2m", "\033[32m", "\033[33m", "\033[0m")

# Units excluded from automatic conversion.
#   5B08 is the $gp unit: a non-zero small-data threshold makes the compiler
#   defer function bodies to the end of the file, so a converted function there
#   must be isolated in its own subsegment first.
SKIP_UNITS = {"5B08"}

# The C type implied by each load or store width.
LOAD_TYPE = {"lw": "int", "lbu": "unsigned char", "lhu": "unsigned short",
             "lb": "signed char", "lh": "short"}
STORE_TYPE = {"sw": "int", "sb": "unsigned char", "sh": "unsigned short"}


def idiom(ins):
    """Return (c_body, return_type, params, [(symbol, type)]) or None."""
    # return GLOBAL;
    m = (len(ins) == 4
         and re.fullmatch(r"lui \$v0, %hi\((\w+)\)", ins[0])
         and re.fullmatch(r"(lw|lbu|lhu|lb|lh) \$v0, %lo\((\w+)\)\(\$v0\)", ins[1])
         and ins[2] == "jr $ra" and ins[3] == "nop")
    if m:
        sym = re.fullmatch(r"lui \$v0, %hi\((\w+)\)", ins[0]).group(1)
        op = re.fullmatch(r"(\w+) .*", ins[1]).group(1)
        t = LOAD_TYPE[op]
        return f"    return {sym};", t, "void", [(sym, t)]

    # GLOBAL = argument;
    if (len(ins) == 4
            and re.fullmatch(r"lui \$at, %hi\((\w+)\)", ins[0])
            and re.fullmatch(r"(sw|sb|sh) \$a0, %lo\((\w+)\)\(\$at\)", ins[1])
            and ins[2] == "jr $ra" and ins[3] == "nop"):
        sym = re.fullmatch(r"lui \$at, %hi\((\w+)\)", ins[0]).group(1)
        op = re.fullmatch(r"(\w+) .*", ins[1]).group(1)
        t = STORE_TYPE[op]
        return f"    {sym} = value;", "void", f"{t} value", [(sym, t)]

    # GLOBAL = 0;
    if (len(ins) == 4
            and re.fullmatch(r"lui \$at, %hi\((\w+)\)", ins[0])
            and re.fullmatch(r"(sw|sb|sh) \$zero, %lo\((\w+)\)\(\$at\)", ins[1])
            and ins[2] == "jr $ra" and ins[3] == "nop"):
        sym = re.fullmatch(r"lui \$at, %hi\((\w+)\)", ins[0]).group(1)
        op = re.fullmatch(r"(\w+) .*", ins[1]).group(1)
        t = STORE_TYPE[op]
        return f"    {sym} = 0;", "void", "void", [(sym, t)]

    # GLOBAL = <constant>;
    if (len(ins) == 5
            and re.fullmatch(r"addiu \$v0, \$zero, (0x[0-9A-F]+|\d+)", ins[0])
            and re.fullmatch(r"lui \$at, %hi\((\w+)\)", ins[1])
            and re.fullmatch(r"(sw|sb|sh) \$v0, %lo\((\w+)\)\(\$at\)", ins[2])
            and ins[3] == "jr $ra" and ins[4] == "nop"):
        value = re.fullmatch(r"addiu \$v0, \$zero, (\S+)", ins[0]).group(1)
        sym = re.fullmatch(r"lui \$at, %hi\((\w+)\)", ins[1]).group(1)
        op = re.fullmatch(r"(\w+) .*", ins[2]).group(1)
        t = STORE_TYPE[op]
        return f"    {sym} = {value};", "void", "void", [(sym, t)]

    return None


def converted_names():
    out = set()
    for path in glob.glob(os.path.join(REPO, BOOT.source_glob)):
        text = open(path).read()
        stubs = set(re.findall(r'INCLUDE_ASM\("[^"]+",\s*(\w+)\)', text))
        for name in re.findall(r"^\w[\w \*]*?(\w+)\(", text, re.M):
            if name not in stubs:
                out.add(name)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--region", default=P.reference)
    args = ap.parse_args()

    done = converted_names()
    hits = []
    pattern = os.path.join(REPO, "asm", args.region, "**", "nonmatchings", "**", "*.s")
    for path in glob.glob(pattern, recursive=True):
        text = open(path).read()
        m = re.search(r"^nonmatching (\S+), 0x([0-9A-Fa-f]+)", text, re.M)
        if not m:
            continue
        name = m.group(1)
        unit = os.path.basename(os.path.dirname(path))
        if name in done or unit in SKIP_UNITS:
            continue
        ins = [re.sub(r"\s+", " ", x).strip()
               for x in re.findall(r"\*/\s+(\S.*)", text)]
        got = idiom(ins)
        if got:
            hits.append((name, unit, int(m.group(2), 16)) + got)

    if not hits:
        print("nothing matches an unambiguous idiom")
        return 0

    print(f"{BOLD}{len(hits)} function(s) match an unambiguous idiom"
          f"{RESET}  ({sum(h[2] for h in hits)} bytes)")
    for name, unit, size, body, ret, params, syms in hits:
        print(f"  {name:<20} [{unit}] {size:>4}b  "
              f"{DIM}{ret} {name}({params}) {{ {body.strip()} }}{RESET}")

    if not args.apply:
        print(f"\n{YELLOW}dry run; pass --apply to write, then `make` to "
              f"verify{RESET}")
        return 0

    # Declare each global nothing declares yet: in the unit when no other
    # file uses it, else in the header of globals decls.home() picks (the
    # boot module's variables.h, unless its declarations are split).
    by_unit = {}
    for name, unit, size, body, ret, params, syms in hits:
        by_unit.setdefault(unit, []).append((name, body, ret, params))
    rel = {u: os.path.join(BOOT.sources, f"{u}.c") for u in by_unit}
    texts = decls.unit_texts(BOOT.name)
    headers = {h: open(os.path.join(REPO, h)).read() for h in decls.HEADERS[BOOT.name][0]}
    sym_units, sym_type = {}, {}
    for name, unit, size, body, ret, params, syms in hits:
        for sym, t in syms:
            sym_units.setdefault(sym, set()).add(rel[unit])
            sym_type.setdefault(sym, t)
    unit_new, need, added = {}, {}, []
    for sym, units in sorted(sym_units.items()):
        if any(re.search(rf"\b{sym}\b", t) for t in headers.values()) or any(
                re.search(rf"^extern[^;]*\b{sym}\b", open(os.path.join(REPO, u)).read(), re.M)
                for u in units):
            continue
        users = set(units) | set(decls.users(BOOT.name, sym, texts))
        line = f"extern {sym_type[sym]} {sym};"
        if len(users) == 1:
            unit_new.setdefault(next(iter(users)), []).append(line)
        else:
            h = decls.home(BOOT.name, sym, sorted(users))
            if h is None:
                print(f"  {YELLOW}{sym}: no header of globals fits; declare it by hand{RESET}")
                continue
            headers[h] = re.sub(r"\n(#endif[^\n]*\n?)$", f"\nextern {sym_type[sym]} {sym};\n\n\\1",
                                headers[h], count=1)
            for u in users:
                need.setdefault(u, set()).add(h)
        added.append(sym)
    for h, text in headers.items():
        if text != open(os.path.join(REPO, h)).read():
            open(os.path.join(REPO, h), "w").write(text)

    written = 0
    for unit, items in by_unit.items():
        src = os.path.join(REPO, BOOT.sources, f"{unit}.c")
        text = open(src).read()
        for h in sorted(need.get(rel[unit], ())):
            text = decls.add_include(text, h)
        if unit_new.get(rel[unit]):
            text = decls.add_unit_decls(text, unit_new[rel[unit]], src)
        for name, body, ret, params in items:
            stub = f'INCLUDE_ASM("asm/{args.region}/main/nonmatchings/{unit}", {name});'
            if stub not in text:
                print(f"  {YELLOW}no stub for {name}{RESET}")
                continue
            text = text.replace(stub, f"{ret} {name}({params}) {{\n{body}\n}}")
            written += 1
        open(src, "w").write(text)

    print(f"\n{GREEN}wrote {written} function(s)"
          f"{RESET}, declared {len(added)} new global(s)")
    print("run `make` to verify the bytes did not move")
    return 0


if __name__ == "__main__":
    import _venv
    _venv.reexec()
    sys.exit(main())
