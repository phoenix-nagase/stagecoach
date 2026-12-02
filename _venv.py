"""Re-run a tool under the repo's .venv python when started with another one.

The tools need python >= 3.10 (maspsx uses `X | Y` types) and the venv has it,
but `tools/foo.py` runs through the shebang's system python.  Each tool calls
reexec() first thing in main.  In a worktree `.venv` may be a symlink to the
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
