#!/bin/sh
# Compile a candidate C file with the period compiler and print the
# instructions it produced, to compare by eye with tools/showfn.sh.
#   tools/ccasm.sh candidate.c [G] [--warnings]   (G: small-data threshold, default 0)
# The compiler fills branch delay slots itself and brackets each filled one
# with `.set noreorder`; a branch or jump outside such a block gets a nop from
# the assembler. Those are printed here as `nop # unfilled`, so the listing
# shows the delay slots the build will have.
# Warnings that cpp/cc1 print for files under include/ are hidden (they say
# nothing about the candidate); --warnings shows them. Errors always show, and
# a crash of cc1 prints its exit status or signal and the last lines of stderr.
# The compiler is the project file's (`[build] compiler`, default
# gcc-2.7.2-psx), and cpp gets the defines it implies (tools/project.py
# compiler prints both).
case "$1" in -h|--help) sed -n '2,14p' "$0" | sed 's/^# *//'; exit 0;; esac
R="$(cd "$(dirname "$0")/.." && pwd)"
cc=$(python3 "$R/tools/project.py" compiler) || exit 1
T=$R/tools/toolchain/${cc%% *}; cppopts=$(python3 "$R/tools/project.py" cpp) || exit 1
show=0
for a in "$@"; do
    shift
    if [ "$a" = "--warnings" ]; then show=1; else set -- "$@" "$a"; fi
done
if [ "$#" -lt 1 ] || [ "$#" -gt 2 ]; then echo "usage: ccasm.sh candidate.c [G] [--warnings]" >&2; exit 1; fi
tmp=$(mktemp -d) || exit 1
# stderr without the warnings (and their `In file included from` context) that
# come from include/; everything else, errors included, stays.
quiet() {
    if [ "$show" = 1 ]; then cat "$1" >&2; return; fi
    awk '/^In file included from|^ +from / { ctx = ctx $0 "\n"; next }
         /(^|\/)include\/[^:]*:[0-9]+:? *warning:/ { ctx = ""; next }
         { printf "%s", ctx; ctx = ""; print }
         END { printf "%s", ctx }' "$1" >&2
}
fail() {   # step status errfile
    quiet "$3"
    if [ "$2" -gt 128 ]; then how="killed by signal $(($2 - 128)) ($(kill -l $(($2 - 128)) 2>/dev/null))"
    else how="exit status $2"; fi
    echo "ccasm: $1 failed: $how" >&2
    if [ -s "$3" ]; then echo "  last lines of stderr:" >&2; tail -n 8 "$3" | sed 's/^/    /' >&2; fi
    rm -rf "$tmp"; exit 1
}
"$T/cpp" $cppopts -I"$R/include" -I"$(dirname "$1")" "$1" "$tmp/x.i" 2>"$tmp/cpp.err"
st=$?; [ $st -ne 0 ] && fail cpp $st "$tmp/cpp.err"
quiet "$tmp/cpp.err"
"$T/cc1" -quiet -O2 -G"${2:-0}" "$tmp/x.i" -o "$tmp/x.s" 2>"$tmp/cc1.err"
st=$?; [ $st -ne 0 ] && fail cc1 $st "$tmp/cc1.err"
quiet "$tmp/cc1.err"
awk '/^[ \t]*\.set[ \t]+noreorder/ { nr = 1 }
     /^[ \t]*\.set[ \t]+reorder/ { nr = 0 }
     /^[ \t]*\./ || /^ #/ || /^$/ || /compiled/ { next }
     { print }
     !nr && $1 ~ /^(j|jal|jr|jalr|b[a-z]+)$/ { print "\tnop\t# unfilled" }' "$tmp/x.s"
rm -rf "$tmp"
