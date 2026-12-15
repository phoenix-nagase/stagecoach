#!/bin/sh
# A function's assembly, compactly, one instruction per line with its address;
# works for matched functions too (disassembled from the built ELF). See
# tools/showfn.py for the usage (the header line, --size, -p, finding the unit).
#   tools/showfn.sh func_801CB834
#   tools/showfn.sh 3610 func_801CB834
#   tools/showfn.sh <program>/<unit> <function>
#   tools/showfn.sh --size -p <program> <function>
#   tools/trycc.py cand.c $(tools/showfn.sh --args <function>)
exec python3 "$(dirname "$0")/showfn.py" "$@"
