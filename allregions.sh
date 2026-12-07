#!/bin/sh
# tools/allregions.sh [--no-map] [region ...]
# Rebuilds every release after a change to the reference release's
# configuration or the shared C: for the reference `make split` and `make`;
# for each other release `tools/regionmap.py <region> --write` (its yaml and
# symbol files from the reference's), `make split REGION=<region>` and
# `make REGION=<region>`. Prints one line per release, the build's last line,
# and exits 1 if any is not "rebuilds byte-identical". The releases and their
# order come from stagecoach.toml ([[releases]]); the order can matter (a
# release may take its names from another's split). Before each make,
# tools/stale.py removes the linked files and any object make 3.81 could
# take for up to date (built in the same second as its source changed), so
# the verdict is never a stale image's.
# --no-map skips regionmap.py and the splits (the C changed, no yaml did).
# With regions named, only those (the reference is always first).
export PATH=/opt/homebrew/opt/mipsel-linux-gnu-binutils/bin:$PATH
cd "$(dirname "$0")/.." || exit 1
case "$1" in -h|--help) sed -n '2,15p' "$0" | sed 's/^# \{0,1\}//'; exit 0;; esac
map=1
if [ "$1" = "--no-map" ]; then map=0; shift; fi
ref=$(./.venv/bin/python tools/project.py releases | head -1)
[ -n "$ref" ] || { echo "no releases in stagecoach.toml"; exit 1; }
regions=${*:-$(./.venv/bin/python tools/project.py regions | tr '\n' ' ')}
log=${TMPDIR:-/tmp}/allregions.$$.log
fail=0
for r in $ref $regions; do
    [ "$r" = "$ref" ] && [ "$seen_ref" = 1 ] && continue
    [ "$r" = "$ref" ] && seen_ref=1
    [ -d "disc/$r" ] || { echo "$r: not extracted (tools/extract.py --region $r)"; continue; }
    if [ $map = 1 ]; then
        if [ "$r" != "$ref" ]; then
            ./.venv/bin/python tools/regionmap.py "$r" --write > "$log" 2>&1 || { echo "$r: regionmap.py failed"; tail -3 "$log"; fail=1; continue; }
        fi
        make split REGION="$r" > "$log" 2>&1 || { echo "$r: make split failed"; tail -3 "$log"; fail=1; continue; }
    fi
    ./.venv/bin/python tools/stale.py "$r" > /dev/null
    make -j4 REGION="$r" > "$log" 2>&1
    last=$(grep -a "byte-identical\|differ" "$log" | tail -1 | sed 's/\x1b\[[0-9;]*m//g')
    if echo "$last" | grep -q "rebuilds byte-identical"; then
        echo "$r: $last"
    else
        echo "$r: FAILED"; grep -a -i "error\|multiple definition\|undefined reference\|differ" "$log" | head -8; fail=1
    fi
done
rm -f "$log"
exit $fail
