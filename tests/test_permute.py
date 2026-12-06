import os
import sys
import unittest

os.environ["STAGECOACH_PROJECT"] = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "stagecoach.toml")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import permute  # noqa: E402


class StripBodies(unittest.TestCase):
    def test_keeps_one_body_and_initialisers(self):
        text = ('int t[2] = { 1, 2 };\n'
                'struct S { int a; } s;\n'
                'static int f(int (*cb)(void)) { if (1) { return "}"[0]; } return \'{\'; }\n'
                'void keep(void) { t[0] = 1; }\n'
                'void g(void)\n{\n    s.a = 0;\n}\n')
        out = permute.strip_bodies(text, "keep")
        self.assertIn("int t[2] = { 1, 2 };", out)
        self.assertIn("struct S { int a; } s;", out)
        self.assertIn("static int f(int (*cb)(void));", out)
        self.assertIn("void keep(void) { t[0] = 1; }", out)
        self.assertIn("void g(void);", out)
        self.assertNotIn("s.a = 0", out)


if __name__ == "__main__":
    unittest.main()
