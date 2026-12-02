#!/bin/sh
# A function's assembly, compactly, one instruction per line with its address;
# works for matched functions too (disassembled from the built ELF). See
# tools/showfn.py for the usage (the header line, --size, -p, finding the unit).
#   tools/showfn.sh func_801CB834
#   tools/showfn.sh 3610 func_801CB834
#   tools/showfn.sh dat00/228B0 func_8005A394
#   tools/showfn.sh --size -p dat00 func_8005A394
exec python3 "$(dirname "$0")/showfn.py" "$@"
