"""Use GP-relative loads and stores for named, sized GCC externs.

Run after maspsx. The linker still resolves every reference. This does
not allocate storage for the extern or change the definition's section.
"""
import argparse
import re
import sys

EXTERN = re.compile(r"(?m)^[ \t]*\.extern[ \t]+(\w+),[ \t]*(\d+)[ \t]*$")
ACCESS = re.compile(
    r"(?m)^([ \t]*(?:l[bh]u?|[ls]w[lr]?|s[bh])[ \t]+\$\w+,[ \t]*)"
    r"(\w+)([+-]\d+)?(?=[ \t]*(?:#.*)?$)"
)


def prepare(text, names, limit):
    requested = set(names)
    declared = {name for name, size in EXTERN.findall(text) if 0 < int(size) <= limit}
    missing = requested - declared
    if missing:
        raise ValueError(f"no sized .extern within -G{limit} for " + ", ".join(sorted(missing)))
    used = set()

    def replace(match):
        prefix, name, offset = match.groups()
        if name not in requested:
            return match[0]
        used.add(name)
        return f"{prefix}%gp_rel({name}{offset or ''})($gp)"

    result = ACCESS.sub(replace, text)
    if requested - used:
        raise ValueError("no direct load or store for " + ", ".join(sorted(requested - used)))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-G", required=True, type=int, help="small-data threshold")
    parser.add_argument("symbols", nargs="+")
    args = parser.parse_args()
    try:
        sys.stdout.write(prepare(sys.stdin.read(), args.symbols, args.G))
    except ValueError as error:
        parser.error(str(error))
