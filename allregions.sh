#!/bin/sh
# tools/allregions.sh [--no-map] [region ...]
# Rebuilds every release after a change to the reference release's
# configuration or the shared C: for the reference `make split` and `make`;
# for each other release `make split REGION=<region>` from its committed
# files, `tools/regionmap.py <region> --write` (its yaml and symbol files
# from the reference's), `make split REGION=<region>` again and
# `make REGION=<region>`. regionmap.py reads the release's own split, and
# the split of the release it takes names from (`names-from`, split first
# when not in this run), so the first split makes its output a function of
# the checked-out files, not of whatever split a checkout last made. Prints
# one line per release, the build's last line, and exits 1 if any is not
# "rebuilds byte-identical". The releases and their
# order come from stagecoach.toml ([[releases]]); the order can matter (a
# release may take its names from another's split). Before each make,
# tools/stale.py removes the linked files and any object make 3.81 could
# take for up to date (built in the same second as its source changed), so
# the verdict is never a stale image's.
# --no-map skips regionmap.py and the splits (the C changed, no yaml did).
# With regions named, only those (the reference is always first).
export PATH=/opt/homebrew/opt/mipsel-linux-gnu-binutils/bin:$PATH
case "$1" in -h|--help) sed -n '2,20p' "$0" | sed 's/^# \{0,1\}//'; exit 0;; esac
cd "$(dirname "$0")/.." || exit 1
map=1
if [ "$1" = "--no-map" ]; then map=0; shift; fi
releases=$(./.venv/bin/python tools/project.py releases) || exit 1
ref=$(printf '%s\n' "$releases" | head -1)
[ -n "$ref" ] || { echo "no releases in stagecoach.toml"; exit 1; }
regions=${*:-$releases}
set -f
for r in $regions; do
    if ! printf '%s\n' "$releases" | grep -Fxq -- "$r"; then
        echo "unknown release: $r" >&2
        exit 1
    fi
done
log=$(mktemp "${TMPDIR:-/tmp}/allregions.XXXXXXXX") || exit 1
trap 'rm -f "$log"' EXIT
fail=0
for r in $ref $regions; do
    [ "$r" = "$ref" ] && [ "$seen_ref" = 1 ] && continue
    [ "$r" = "$ref" ] && seen_ref=1
    [ -d "disc/$r" ] || { echo "$r: not extracted (tools/extract.py --region $r)"; fail=1; continue; }
    if [ $map = 1 ]; then
        if [ "$r" != "$ref" ]; then
            from=$(sed -n 's/^names-from[[:space:]]*\([a-z0-9]*\).*/\1/p' "config/$r/regionmap.txt" 2>/dev/null)
            for s in $from $r; do
                case " $split " in *" $s "*) continue;; esac
                make split REGION="$s" > "$log" 2>&1 || { echo "$r: make split REGION=$s failed"; tail -3 "$log"; fail=1; continue 2; }
            done
            ./.venv/bin/python tools/regionmap.py "$r" --write > "$log" 2>&1 || { echo "$r: regionmap.py failed"; tail -3 "$log"; fail=1; continue; }
        fi
        make split REGION="$r" > "$log" 2>&1 || { echo "$r: make split failed"; tail -3 "$log"; fail=1; continue; }
    fi
    split="$split $r"
    ./.venv/bin/python tools/stale.py "$r" > /dev/null || { echo "$r: stale.py failed"; fail=1; continue; }
    make -j4 REGION="$r" > "$log" 2>&1 || { echo "$r: make failed"; tail -8 "$log"; fail=1; continue; }
    last=$(grep -a "byte-identical\|differ" "$log" | tail -1 | sed 's/\x1b\[[0-9;]*m//g')
    if echo "$last" | grep -Fq "rebuilds byte-identical"; then
        echo "$r: $last"
    else
        echo "$r: FAILED"; grep -a -i "error\|multiple definition\|undefined reference\|differ" "$log" | head -8; fail=1
    fi
done
exit $fail
