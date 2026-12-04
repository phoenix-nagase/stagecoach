#!/bin/sh
# tools/allregions.sh [--no-map] [region ...]
# Rebuilds every release after a change to the USA configuration or the shared
# C: for USA `make split` and `make`; for each other release
# `tools/regionmap.py <region> --write` (its yaml and symbol files from
# USA's), `make split REGION=<region>` and `make REGION=<region>`. Prints one
# line per release, the build's last line, and exits 1 if any is not
# "rebuilds byte-identical". The order matters: jpn takes its names from
# jpn1's split and ger from fra's (docs/regions.md).
# --no-map skips regionmap.py and the splits (the C changed, no yaml did).
# With regions named, only those (usa is always first).
export PATH=/opt/homebrew/opt/mipsel-linux-gnu-binutils/bin:$PATH
cd "$(dirname "$0")/.." || exit 1
case "$1" in -h|--help) sed -n '2,13p' "$0" | sed 's/^# \{0,1\}//'; exit 0;; esac
map=1
if [ "$1" = "--no-map" ]; then map=0; shift; fi
regions=${*:-"eur fra ger jpn1 jpn"}
log=${TMPDIR:-/tmp}/allregions.$$.log
fail=0
for r in usa $regions; do
    [ "$r" = usa ] && [ "$seen_usa" = 1 ] && continue
    [ "$r" = usa ] && seen_usa=1
    [ -d "disc/$r" ] || { echo "$r: not extracted (tools/extract.py --region $r)"; continue; }
    if [ $map = 1 ]; then
        if [ "$r" != usa ]; then
            ./.venv/bin/python tools/regionmap.py "$r" --write > "$log" 2>&1 || { echo "$r: regionmap.py failed"; tail -3 "$log"; fail=1; continue; }
        fi
        make split REGION="$r" > "$log" 2>&1 || { echo "$r: make split failed"; tail -3 "$log"; fail=1; continue; }
    fi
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
