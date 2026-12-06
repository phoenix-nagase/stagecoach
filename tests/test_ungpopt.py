"""tools/ungpopt.py: deferred function bodies go back; read-only data keeps the compiler's order."""
import os
import subprocess
import sys
import tempfile
import unittest
os.environ["STAGECOACH_PROJECT"] = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "stagecoach.toml")

TOOL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "ungpopt.py")

# What cc1 writes under -G8 for two functions: f, with a switch, and g, which
# uses a string. The main stream has a marker for each function and g's
# literal; the bodies, f's with its jump table, come after everything.
COMPILED = """\t.file\t1 "x.c"
\t.sdata
\t.globl\tcount
\t.align\t2
count:
\t.word\t3
\t.text
\t.align\t2
\t.globl\tf
\t.rdata
\t.align\t2
$LC0:
\t.ascii\t"Not enough mem\\000"
\t.text
\t.align\t2
\t.globl\tg
\t.extern\tputs, 0
\t.text
\t.ent\tf
f:
\tjr\t$31
\t.rdata
\t.align\t3
$L9:
\t.word\t$L5
\t.text
\t.end\tf
\t.ent\tg
g:
\tjr\t$31
\t.end\tg
"""


class UngpoptTest(unittest.TestCase):
    def run_tool(self, text):
        with tempfile.TemporaryDirectory() as d:
            src, dst = os.path.join(d, "in.s"), os.path.join(d, "out.s")
            with open(src, "w") as f:
                f.write(text)
            r = subprocess.run([sys.executable, TOOL, src, dst], capture_output=True, text=True,
                               env=dict(os.environ, TOOLS_VENV_REEXEC="1"))
            self.assertEqual(r.returncode, 0, r.stderr)
            with open(dst) as f:
                return f.read()

    def test_bodies_return_to_their_markers(self):
        out = self.run_tool(COMPILED)
        self.assertLess(out.index("\t.globl\tf\n"), out.index("\t.ent\tf\n"))
        self.assertLess(out.index("\t.end\tf\n"), out.index("\t.globl\tg\n"))
        self.assertLess(out.index("\t.globl\tg\n"), out.index("\t.ent\tg\n"))
        self.assertLess(out.index(".extern\tputs"), out.index("\t.ent\tf\n"))

    def test_literals_stay_ahead_of_jump_tables(self):
        """g's literal was written before f's deferred body, so it precedes
        f's table in .rdata; putting f back must not reverse them."""
        out = self.run_tool(COMPILED)
        self.assertLess(out.index("Not enough mem"), out.index("$L9:"))
        self.assertEqual(out.count("Not enough mem"), 1)
        # The table stays inside its function's body, in function order.
        self.assertLess(out.index("\t.ent\tf\n"), out.index("$L9:"))
        self.assertLess(out.index("$L9:"), out.index("\t.end\tf\n"))

    def test_a_constant_after_an_assembly_stub_is_hoisted(self):
        """The compiler writes no #NO_APP before a constant it outputs right
        after a stub; the constant still goes ahead of the stub's table."""
        text = COMPILED.replace(
            "\t.rdata\n\t.align\t2\n$LC0:",
            " #APP\n\t.section .text\n    .include \"stub.s\"\n    .set at\n"
            "\t.rdata\n\t.align\t2\n$LC0:")
        out = self.run_tool(text)
        self.assertLess(out.index("Not enough mem"), out.index('.include "stub.s"'))
        self.assertLess(out.index("\t.end\tf\n"), out.index("\t.globl\tg\n"))

    def test_an_include_rodata_block_keeps_its_place_among_the_literals(self):
        """A constant included as assembly before a function goes to the top
        with the literals, ahead of the literals of later functions."""
        text = COMPILED.replace(
            "\t.rdata\n\t.align\t2\n$LC0:",
            " #APP\n\t.include \"include/macro.inc\"\n\t.section .rodata\n    .include \"tbl.s\"\n"
            ".section .text\n\t.section .text\n    .include \"stub.s\"\n #NO_APP\n"
            "\t.rdata\n\t.align\t2\n$LC0:")
        out = self.run_tool(text)
        self.assertLess(out.index('.include "tbl.s"'), out.index("Not enough mem"))
        self.assertLess(out.index("Not enough mem"), out.index("$L9:"))
        self.assertLess(out.index('.include "tbl.s"'), out.index("\t.globl\tf\n"))
        # The macros the included file uses come first, once.
        self.assertLess(out.index('include/macro.inc'), out.index('.include "tbl.s"'))
        self.assertEqual(out.count('include/macro.inc'), 1)

    def test_a_literal_after_an_assembly_stub_is_hoisted_too(self):
        """The compiler writes the literal of the function after a stub
        before the #NO_APP that closes the stub's block."""
        literal = "\t.rdata\n\t.align\t2\n$LC0:\n\t.ascii\t\"Not enough mem\\000\"\n"
        stub = " #APP\n\t.section .text\n    .include \"stub.s\"\n\n"
        self.assertIn(literal + "\t.text\n", COMPILED)
        first = "\t.rdata\n\t.align\t2\n$LC1:\n\t.ascii\t\"first\\000\"\n\t.text\n"
        text = COMPILED.replace(literal + "\t.text\n", first + stub + literal + " #NO_APP\n\t.text\n", 1)
        out = self.run_tool(text)
        self.assertLess(out.index("first"), out.index("Not enough mem"))
        self.assertLess(out.index("Not enough mem"), out.index(" #APP"))
        self.assertLess(out.index("Not enough mem"), out.index("$L9:"))
        self.assertIn(".include \"stub.s\"\n\n #NO_APP\n", out)

    def test_other_data_stays_in_place(self):
        out = self.run_tool(COMPILED)
        self.assertLess(out.index("count:"), out.index("\t.globl\tf\n"))

    def test_a_data_section_attribute_is_written_as_data(self):
        text = """\t.sdata
\t.align\t2
$LC0:
\t.ascii\t"EASY\\000"
\t.globl\tlabels
\t.section .data,"aw",@progbits
\t.align\t2
labels:
\t.word\t$LC0
"""
        out = self.run_tool(text)
        self.assertNotIn(".section .data", out)
        self.assertIn("\t.globl\tlabels\n\t.data\n\t.align\t2\nlabels:", out)

    def test_a_cleared_section_attribute_is_written_short(self):
        text = """\t.globl\tsmall
\t.section .sbss,"aw",@progbits
\t.align\t2
small:
\t.space\t4
\t.globl\tbig
\t.section .bss,"aw",@progbits
\t.align\t3
big:
\t.space\t24
"""
        out = self.run_tool(text)
        self.assertNotIn("@progbits", out)
        self.assertIn("\t.section .sbss\n\t.align\t2\nsmall:", out)
        self.assertIn("\t.section .bss\n\t.align\t3\nbig:", out)


if __name__ == "__main__":
    unittest.main()
