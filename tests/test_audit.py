#!/usr/bin/env python3
"""Checks of audit.py on synthetic repositories:
    python3 -m unittest discover -s tests -p test_audit.py"""
import os
import subprocess
import sys
import tempfile
import unittest

os.environ["STAGECOACH_PROJECT"] = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "stagecoach.toml")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import audit  # noqa: E402

# The maintainer's own list must not change what these tests see.
os.environ["AUDIT_PRIVATE_TERMS"] = os.path.join(tempfile.gettempdir(), "no-such-private-terms.txt")
NOREPLY = "1+someone@users.noreply.github.com"


def write(root, rel, data):
    p = os.path.join(root, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb" if isinstance(data, bytes) else "w") as f:
        f.write(data)


class Audit(unittest.TestCase):
    def run_audit(self, files, config=None, untracked=None):
        with tempfile.TemporaryDirectory() as d:
            subprocess.run(["git", "init", "-q", d], check=True)
            for rel, data in files.items():
                write(d, rel, data)
            if config is not None:
                write(d, ".audit.toml", config)
            subprocess.run(["git", "-C", d, "add", "-A"], check=True)
            for rel, data in (untracked or {}).items():
                write(d, rel, data)
            errors, warnings = audit.audit_repo(d)
        return [str(e) for e in errors], warnings

    def test_clean_tree_passes(self):
        errors, _ = self.run_audit({
            "docs/method.md": "See [rules](rules/sched.md) and the account phoenix-nagase.\n",
            "docs/rules/sched.md": "x\n",
            "README.md": "[m](docs/method.md#x) [w](https://example.org)\n",
        })
        self.assertEqual(errors, [])

    def test_untracked_files_are_not_read(self):
        errors, _ = self.run_audit({"a.md": "x\n"}, untracked={"asm/x.s": "nop\n"})
        self.assertEqual(errors, [])

    def test_private_terms(self):
        errors, _ = self.run_audit({
            "docs/a.md": "Phoenix is here\nmail me@example.com\n/Users/someone/x\n"
                         "see docs/orchestration.md\nkey sk-ant-" + "a" * 20 + "\n",
            "src/a.c": "/* the decomp.me scratch */\n",
        })
        joined = "\n".join(errors)
        for frag in ("a.md:1:", "a.md:2:", "a.md:3:", "a.md:4:", "a.md:5:", "src/a.c:1:"):
            self.assertIn(frag, joined)

    def test_public_tool_names_pass(self):
        errors, _ = self.run_audit({"docs/a.md": "drafts/parked.txt, llmloop.py, OpenRouter, .claude\n"})
        self.assertEqual(errors, [])

    def test_allowed_term_in_named_file(self):
        cfg = '[[allow]]\nterms = ["email"]\nfiles = ["tool.py"]\n'
        errors, _ = self.run_audit({"tool.py": "A = 'x@example.com'\n"}, cfg)
        self.assertEqual(errors, [])
        errors, _ = self.run_audit({"other.py": "A = 'x@example.com'\n"}, cfg)
        self.assertEqual(len(errors), 1)

    def test_missing_link_target(self):
        errors, _ = self.run_audit({"docs/a.md": "[x](gone.md) [y](https://example.org) [z](#here)\n"})
        self.assertEqual(len(errors), 1)
        self.assertIn("link target missing", errors[0])

    def test_disassembly(self):
        errors, _ = self.run_audit({
            "asm/x.s": "nop\n",
            "docs/a.md": "glabel func_80010000\n",
            "tests/t.py": "L = '/* 100 80020000 27BDFFE8 */  addiu $sp, $sp, -0x18'\n",
        })
        self.assertEqual(len(errors), 3, errors)

    def test_binary(self):
        files = {"img.bin": b"\x00\x01\x02"}
        errors, _ = self.run_audit(files)
        self.assertEqual(len(errors), 1)
        errors, _ = self.run_audit(files, 'binary_allow = ["img.bin"]\n')
        self.assertEqual(errors, [])

    def test_quoted_instructions_pass(self):
        errors, warnings = self.run_audit({
            "docs/a.md": "retail has `addu v0,v1,v0` here\nor at least not\n"
                         "and `lw $v0, 4($a0)`\n`jr $ra` then `nop`\n",
            "src/a.c": "int x; /* sll v1,v0,2 */\nint addu;\n",
        })
        self.assertEqual(errors, [])
        self.assertEqual(warnings, [])

    LISTING = ("text\n\n    addiu sp,sp,-24\n    sw ra,16(sp)\n    jal func_80012345\n\nmore\n")

    def test_listing_fails_until_reviewed(self):
        errors, _ = self.run_audit({"docs/a.md": self.LISTING})
        self.assertEqual(len(errors), 1)
        self.assertIn("docs/a.md:3: listing of 3 instruction lines (to 5)", errors[0])
        h = audit.listing_hash(self.LISTING.split("\n")[2:5])
        self.assertIn(h, errors[0])
        cfg = '[[reviewed_listing]]\nfile = "docs/a.md"\nhash = "%s"\nreason = "made up"\n' % h
        errors, _ = self.run_audit({"docs/a.md": self.LISTING}, cfg)
        self.assertEqual(errors, [])
        # a changed listing, or the same one in another file, is reviewed again
        errors, _ = self.run_audit({"docs/a.md": self.LISTING.replace("-24", "-32"),
                                    "docs/b.md": self.LISTING}, cfg)
        self.assertEqual(len(errors), 2)

    def test_listing_in_comments_text_and_two_lines(self):
        errors, _ = self.run_audit({
            "x.py": "# lui at,0x8001\n# addiu at,at,4\n# jr $ra\n",
            "notes.txt": "lui at,0x8001\naddiu at,at,4\njr $ra\n",
            "src/a.c": "/* lui v0,0x8001\n * lw v0,4(v0)\n */\nint lw;\n",
        })
        self.assertEqual(len(errors), 2, errors)
        self.assertTrue(any("x.py:1:" in e for e in errors))
        self.assertTrue(any("notes.txt:1:" in e for e in errors))

    def test_submodule_is_skipped(self):
        with tempfile.TemporaryDirectory() as d:
            sub = os.path.join(d, "sub")
            subprocess.run(["git", "init", "-q", sub], check=True)
            write(sub, "x.s", "nop\n")
            subprocess.run(["git", "-C", sub, "add", "-A"], check=True)
            subprocess.run(["git", "-C", sub, "-c", "user.name=t", "-c", "user.email=" + NOREPLY,
                            "commit", "-qm", "x"], check=True)
            subprocess.run(["git", "init", "-q", os.path.join(d, "top")], check=True)
            top = os.path.join(d, "top")
            os.rename(sub, os.path.join(top, "tools"))
            subprocess.run(["git", "-C", top, "add", "tools"], check=True, capture_output=True)
            self.assertEqual(audit.audit_repo(top)[0], [])
            self.assertEqual(len(audit.audit_repo(os.path.join(top, "tools"))[0]), 1)

    def test_name_containing_phoenix_is_a_warning(self):
        errors, warnings = self.run_audit({"ghidra/PhoenixX.java": "class PhoenixX {}\n"})
        self.assertEqual(errors, [])
        self.assertEqual(len(warnings), 2)


class Commits(unittest.TestCase):
    def repo_with_commit(self, d, email, message="Add a file", terms=None):
        subprocess.run(["git", "init", "-q", d], check=True)
        write(d, "README.md", "A game.\n")
        subprocess.run(["git", "-C", d, "add", "-A"], check=True)
        subprocess.run(["git", "-C", d, "-c", "user.name=someone", "-c", "user.email=" + email,
                        "commit", "-q", "-m", message], check=True)
        private = []
        if terms:
            p = os.path.join(d, "..", os.path.basename(d) + "-terms.txt")
            with open(p, "w") as f:
                f.write(terms)
            private = audit.private_terms(p)
        errors, _ = audit.audit_repo(d, private=private)
        return [str(e) for e in errors]

    def test_noreply_commit_passes(self):
        with tempfile.TemporaryDirectory() as d:
            msg = "Add a file\n\nCo-Authored-By: A Model <noreply@example.com>"
            self.assertEqual(self.repo_with_commit(d, NOREPLY, msg), [])

    def test_personal_email_fails(self):
        with tempfile.TemporaryDirectory() as d:
            errors = self.repo_with_commit(d, "someone@example.com")
            self.assertEqual(len(errors), 2, errors)  # author and committer
            self.assertIn("is not a no-reply address", errors[0])

    def test_message_with_email_or_home_path_fails(self):
        with tempfile.TemporaryDirectory() as d:
            errors = self.repo_with_commit(d, NOREPLY, "Fix\n\nseen in /Users/me/x, ask me@example.com")
            self.assertEqual(len(errors), 2, errors)

    def test_private_term_in_message_fails_without_naming_it(self):
        with tempfile.TemporaryDirectory() as d:
            errors = self.repo_with_commit(d, NOREPLY, "Built on MyHost", terms="# hosts\nmyhost\n")
            self.assertEqual(len(errors), 1, errors)
            self.assertIn("line 2 of the private list", errors[0])
            self.assertNotIn("myhost", errors[0].lower())

    def test_pushed_commits_are_not_checked(self):
        with tempfile.TemporaryDirectory() as d:
            self.repo_with_commit(d, "someone@example.com")
            subprocess.run(["git", "-C", d, "update-ref", "refs/remotes/origin/main", "HEAD"], check=True)
            errors, _ = audit.audit_repo(d, private=[])
            self.assertEqual(errors, [])


class PrivateTerms(unittest.TestCase):
    def test_term_in_a_file_fails_as_a_whole_word(self):
        with tempfile.TemporaryDirectory() as d, tempfile.NamedTemporaryFile("w", suffix=".txt") as t:
            t.write("Jane Example\n")
            t.flush()
            subprocess.run(["git", "init", "-q", d], check=True)
            write(d, "a.md", "Thanks, jane example.\n")
            write(d, "b.md", "JaneExampleware is fine.\n")
            subprocess.run(["git", "-C", d, "add", "-A"], check=True)
            errors, _ = audit.audit_repo(d, private=audit.private_terms(t.name))
            errors = [str(e) for e in errors]
            self.assertEqual(len(errors), 1, errors)
            self.assertIn("a.md:1:", errors[0])

    def test_no_file_means_no_terms(self):
        self.assertEqual(audit.private_terms("/nonexistent/terms.txt"), [])


if __name__ == "__main__":
    unittest.main()
