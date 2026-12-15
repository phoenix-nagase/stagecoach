#!/usr/bin/env python3
"""Checks of tools/dtcheck.py, the delta time checks:  python3 tools/tests/test_dtcheck.py"""
import contextlib
import io
import math
import os
import sys
import tempfile
import unittest
from fractions import Fraction

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import dtcheck  # noqa: E402

STATE = r"state: step (?P<step>\d+): (?P<x>-?\d+) (?P<y>-?\d+) (?P<angle>-?\d+)"


class Clock(unittest.TestCase):
    def run_steps(self, dt, n):
        """[(game steps completed, the whole times crossed, every(count, 4))]
        for n steps of dt, the count the whole part of the time at each
        step's start (the game counts in the step that completes one)."""
        c = dtcheck.Clock()
        out = []
        for _ in range(n):
            count = int(c.t)
            w = c.begin(dt)
            out.append((w, [k for k in range(count, count + 3) if c.crossed(count, k)], c.every(count, 4)))
            c.end()
        return c, out

    def test_steps_add_up_exactly(self):
        c, out = self.run_steps(Fraction(5, 24), 24)
        self.assertEqual(c.t, 5)
        self.assertEqual(sum(w for w, _, _ in out), 5)
        self.assertEqual(c.fraction(), 0)

    def test_a_time_is_crossed_in_one_step(self):
        for dt in (Fraction(1), Fraction(1, 2), Fraction(5, 24), Fraction(1, 4), Fraction(2, 11)):
            c, out = self.run_steps(dt, 200)
            crossed = [k for _, ks, _ in out for k in ks]
            # each whole time in [0, t) once, in order
            self.assertEqual(crossed, list(range(math.ceil(c.t))), dt)
            # every 4th time, once each
            self.assertEqual(sum(e for _, _, e in out), math.ceil(c.t / 4), dt)

    def test_steps_of_one_are_the_games_own_tests(self):
        c = dtcheck.Clock()
        for count in range(20):
            self.assertEqual(c.begin(1), 1)
            self.assertTrue(c.crossed(count, count))
            self.assertFalse(c.crossed(count, count + 1))
            self.assertEqual(c.every(count, 3, 1), int((count + 1) % 3 == 0))
            c.end()

    def test_a_step_longer_than_the_games(self):
        c = dtcheck.Clock()
        self.assertEqual(c.begin(Fraction(3, 2)), 1)
        c.end()
        self.assertEqual(c.begin(Fraction(3, 2)), 2)
        # the step covers [1.5, 3): the time 2 is in it, 3 is the next's
        self.assertEqual(c.every(1, 1), 1)
        self.assertTrue(c.crossed(1, 2))
        self.assertFalse(c.crossed(1, 3))
        c.end()
        self.assertEqual(c.t, 3)

    def test_no_step_of_no_length(self):
        with self.assertRaises(ValueError):
            dtcheck.Clock().begin(0)


class FrameStep(unittest.TestCase):
    def test_kinds(self):
        f = dtcheck.frame_step
        self.assertEqual(f(1 / 144, 144), (Fraction(5, 24), dtcheck.ON_TIME))
        self.assertEqual(f(0.0072, 144), (Fraction(5, 24), dtcheck.ON_TIME))    # within a tenth
        self.assertEqual(f(1 / 60, 60), (Fraction(1, 2), dtcheck.ON_TIME))
        self.assertEqual(f(1 / 165, 165), (Fraction(2, 11), dtcheck.ON_TIME))
        # 0.3 of a game step, in 9216ths (144 * 64)
        self.assertEqual(f(0.010, 144), (Fraction(2765, 9216), dtcheck.MEASURED))
        self.assertEqual(f(0.05, 144), (Fraction(1), dtcheck.CAPPED))
        self.assertEqual(f(0.2, 144), (Fraction(5, 24), dtcheck.WAIT))
        self.assertEqual(f(0, 144), (Fraction(5, 24), dtcheck.WAIT))
        self.assertEqual(f(0.0001, 144), (Fraction(1, 32), dtcheck.SHORTEST))
        # a display slower than 30 a second: every frame a game step
        self.assertEqual(f(1 / 20, 20), (Fraction(1), dtcheck.ON_TIME))

    def test_on_time_frames_add_up_to_game_steps(self):
        c = dtcheck.Clock()
        for i in range(144):
            c.begin(dtcheck.frame_step(1 / 144 * (1.05 if i % 2 else 0.95), 144)[0])
            c.end()
        self.assertEqual(c.t, 30)


def log(rows):
    return "\n".join("state: step %d: %d %d %d" % r for r in rows) + "\n"


class Logs(unittest.TestCase):
    def test_keyed_needs_a_step_group(self):
        with self.assertRaises(SystemExit):
            dtcheck.keyed("x", r"(?P<x>\d+)")

    def test_keyed_by_step_and_key(self):
        text = "a 1 k3: 5\na 1 k4: 6\na 2 k3: 7\nnoise\n"
        got = dtcheck.keyed(text, r"a (?P<step>\d+) (?P<key>k\d+): (?P<v>\d+)")
        self.assertEqual(sorted(got), [(1, "k3"), (1, "k4"), (2, "k3")])
        self.assertEqual(got[(1, "k4")]["v"], "6")

    def test_same(self):
        base = dtcheck.keyed(log([(1, 0, 0, 0), (2, 10, 0, 5), (3, 20, 0, 10)]), STATE)
        run = dtcheck.keyed(log([(1, 0, 0, 0), (2, 10, 0, 5), (3, 20, 1, 10), (4, 30, 1, 15)]), STATE)
        failures, got = dtcheck.same(base, base)
        self.assertEqual((failures, got["lines"]), ([], 3))
        failures, got = dtcheck.same(base, run)
        self.assertEqual(len(failures), 1)
        self.assertIn("the first at step 3", failures[0])
        self.assertEqual((got["differ"], got["only_run"]), (1, 1))

    def test_each(self):
        line = r"t (?P<step>\d+) (?P<key>a\d+) .*"
        base = dtcheck.keyed("t 1 a1 x=1 y=2\nt 1 a2 x=5 y=5\nt 2 a1 x=2 y=2\nt 2 a2 x=6 y=5\n"
                             "t 3 a1 x=3 y=2\nt 3 a2 x=7 y=5\n", line)
        run = dtcheck.keyed("t 1 a1 x=1 y=2\nt 1 a2 x=5 y=5\nt 2 a1 x=2 y=2\nt 2 a2 x=6 y=6\n"
                            "t 3 a1 x=4 y=2\nt 3 a2 x=8 y=7 z=1\n", line)
        self.assertEqual(dtcheck.each(base, base), [])
        self.assertEqual(dtcheck.each(base, run), [(2, "a2", [("y=5", "y=6")]), (3, "a1", [("x=3", "x=4")])])

    def test_bounds(self):
        # the baseline flies 100 a step along x; the run is off by 30 at step 3
        base = dtcheck.keyed(log([(n, 100 * n, 0, 4090) for n in range(1, 6)]), STATE)
        run = dtcheck.keyed(log([(1, 100, 0, 4090), (2, 200, 0, 4094), (3, 330, 0, 2),
                                 (4, 400, 0, 4090), (5, 500, 0, 4090)]), STATE)
        lim = dtcheck.parse_limit
        self.assertEqual(lim("12"), ("abs", 12.0))
        self.assertEqual(lim("2%"), ("rel", 0.02))
        self.assertEqual(lim("0.5steps"), ("steps", 0.5))
        failures, got = dtcheck.bounds(base, run, {"x,y": lim("30")})
        self.assertEqual((failures, got["x,y"]["most"], got["x,y"]["at"][0]), ([], 30.0, 3))
        failures, _ = dtcheck.bounds(base, run, {"x,y": lim("0.2steps")})
        self.assertEqual(len(failures), 1)
        self.assertIn("x,y at step 3", failures[0])
        failures, _ = dtcheck.bounds(base, run, {"x": lim("10%")})
        self.assertEqual(failures, [])      # 30 of 300
        # an angle the short way round: 2 against 4090 is 8 units
        failures, got = dtcheck.bounds(base, run, {"angle": lim("8")}, {"angle": 4096})
        self.assertEqual((failures, got["angle"]["most"]), ([], 8.0))
        failures, _ = dtcheck.bounds(base, run, {"angle": lim("8")})
        self.assertEqual(len(failures), 1)


def frames_log(times_places, steps):
    lines = ["step %d: %g" % s for s in steps]
    lines += ["frame %g: %g" % f for f in times_places]
    return "\n".join(lines) + "\n"


FRAME = r"frame (?P<time>[\d.]+): (?P<x>-?[\d.]+)"
STEP = r"step (?P<step>\d+): (?P<x>-?[\d.]+)"


class Smooth(unittest.TestCase):
    def check(self, frames, steps, **kw):
        text = frames_log(frames, steps)
        fr = dtcheck.frame_times([dict(m.groupdict()) for m in __import__("re").finditer(FRAME, text)])
        st = {k[0]: d for k, d in dtcheck.keyed(text, STEP).items()}
        return dtcheck.smooth(fr, st, ["x"], **kw)

    def test_even_frames(self):
        steps = [(n, 100 * n) for n in range(0, 11)]
        frames = [(k / 4, 25 * k) for k in range(0, 40)]
        failures, got = self.check(frames, steps)
        self.assertEqual(failures, [])
        self.assertAlmostEqual(got["most"], 1.0)
        self.assertEqual(got["frames"], 39)

    def test_a_frame_that_stands_then_catches_up(self):
        steps = [(n, 100 * n) for n in range(0, 11)]
        frames = [(k / 4, 25 * k) for k in range(0, 40)]
        frames[9] = (9 / 4, 200)       # stood at 2.0 for a frame, then moves 50
        failures, got = self.check(frames, steps)
        self.assertEqual(got["over"], 1)
        self.assertAlmostEqual(got["most"], 2.0)
        self.assertTrue(any("move more than" in f for f in failures))

    def test_frames_that_stand_then_catch_up_a_step(self):
        steps = [(n, 100 * n) for n in range(0, 11)]
        frames = [(k / 4, 25 * k) for k in range(0, 40)]
        for k in range(16, 20):
            frames[k] = (k / 4, 400)   # drawn at the game step's pose until the next
        failures, got = self.check(frames, steps, share=10)
        self.assertGreaterEqual(got["spikes"], 1)
        self.assertTrue(any("caught up" in f for f in failures))

    def test_time_going_back_and_cuts(self):
        steps = [(n, 100 * n) for n in range(0, 6)] + [(6, 5000), (7, 5100), (8, 5200)]
        frames = [(k / 2, 50 * k) for k in range(0, 12)] + [(6, 5000), (6.5, 5050), (7, 5100), (6.5, 5050)]
        failures, got = self.check(frames, steps, cut=1000)
        self.assertEqual(got["back"], 1)
        self.assertEqual(got["over"], 0)      # the cut at step 5 to 6 is left out
        self.assertEqual(len(failures), 1)

    def test_step_and_part(self):
        fr = dtcheck.frame_times([{"step": "3", "part": "1024", "time": None}], parts=4096)
        self.assertEqual(fr[0][0], 3.25)


class Main(unittest.TestCase):
    def run_main(self, argv, files):
        with tempfile.TemporaryDirectory() as d:
            paths = {}
            for name, text in files.items():
                paths[name] = os.path.join(d, name)
                with open(paths[name], "w") as f:
                    f.write(text)
            argv = [paths.get(a, a) for a in argv]
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = dtcheck.main(argv)
        return rc, out.getvalue()

    def test_same_and_bounds(self):
        base = log([(n, 100 * n, 0, 0) for n in range(1, 4)])
        run = log([(1, 100, 0, 0), (2, 205, 0, 0), (3, 300, 0, 0)])
        rc, out = self.run_main(["same", "base", "base", "--line", STATE], {"base": base})
        self.assertEqual(rc, 0)
        self.assertIn("same: 3 lines", out)
        rc, out = self.run_main(["same", "base", "run", "--line", STATE], {"base": base, "run": run})
        self.assertEqual(rc, 1)
        rc, out = self.run_main(["same", "base", "run", "--line", STATE, "--each"], {"base": base, "run": run})
        self.assertEqual(rc, 1)
        self.assertIn("each: 1 of 1 keys go apart\n  step 2: 200 / 205", out)
        rc, out = self.run_main(["bounds", "base", "run", "--line", STATE, "--bound", "x,y=0.1steps"],
                                {"base": base, "run": run})
        self.assertEqual(rc, 0, out)
        self.assertIn("bounds: x,y off by at most 5 (step 2); 0 steps past 0.1steps", out)

    def test_smooth(self):
        text = frames_log([(k / 2, 50 * k) for k in range(0, 20)], [(n, 100 * n) for n in range(0, 11)])
        rc, out = self.run_main(["smooth", "run", "--frame", FRAME, "--step", STEP, "--vector", "x"], {"run": text})
        self.assertEqual(rc, 0, out)
        self.assertIn("the most move of a frame, of its share: 1.00", out)

    def test_steps(self):
        rc, out = self.run_main(["steps", "--rate", "144", "times"], {"times": "0.00694\n0.05\n0.2\n0.0001\n"})
        self.assertEqual(rc, 0)
        self.assertIn("on time 1, wait 1, capped 1, shortest 1", out)


if __name__ == "__main__":
    unittest.main()
