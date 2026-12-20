#!/bin/sh
# tools/datacheck.sh
# The checks every data-move commit passes besides tools/allregions.sh: the
# tools' unit tests, the tag lint, the stub rows, and the two measures of the
# move (tools/decls.py; the data bytes of the reference release's objdiff
# report by program).
export PATH=/opt/homebrew/opt/mipsel-linux-gnu-binutils/bin:$PATH
case "$1" in -h|--help) sed -n '2,6p' "$0" | sed 's/^# \{0,1\}//'; exit 0;; esac
cd "$(dirname "$0")/.." || exit 1
rc=0
log=$(mktemp "${TMPDIR:-/tmp}/datacheck.XXXXXXXX") || exit 1
trap 'rm -f "$log"' EXIT
if ./.venv/bin/python -m unittest discover -s tools/tests -p "test_*.py" >"$log" 2>&1; then
    grep -E "^(Ran|OK)" "$log"
else
    cat "$log" >&2
    rc=1
fi
./.venv/bin/python tools/tags.py --lint || { echo "tags.py --lint failed"; rc=1; }
./.venv/bin/python tools/tags.py --stubs >/dev/null || { echo "tags.py --stubs failed"; rc=1; }
./.venv/bin/python tools/decls.py || rc=1
./.venv/bin/python tools/objdiff_report.py >"$log" && ./.venv/bin/python -c "
import json, sys
r = json.load(sys.stdin)
for c in r['categories']:
    m = c['measures']
    print('data in C  %-6s %7d / %7d  %5.1f%%' % (c['id'], m['matched_data'], m['total_data'], m['matched_data_percent']))
" <"$log" || rc=1
exit $rc
