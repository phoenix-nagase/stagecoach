"""Re-run a tool under the repo's .venv python when started with another one.

The tools target Python 3.11 or later (tomllib),
but `tools/foo.py` runs through the shebang's system python.  Tools can call
reexec() before main.  In a worktree `.venv` may be a symlink to the
main checkout's venv or absent; both are handled (absent: do nothing).  The
environment variable guards against re-exec loops.
"""
import os
import sys

_GUARD = "TOOLS_VENV_REEXEC"


def reexec():
    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    venv = os.path.join(repo, ".venv")
    py = os.path.join(venv, "bin", "python")
    if os.environ.get(_GUARD) or not os.path.exists(py):
        return
    if os.path.realpath(sys.prefix) == os.path.realpath(venv):
        return
    os.environ[_GUARD] = "1"
    os.execv(py, [py] + sys.argv)
