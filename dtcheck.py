#!/usr/bin/env python3
"""dtcheck.py: checks of a port that steps a console game's logic at another
rate (delta time), from its own logs, and the clock those checks assume.

A port with delta time runs the game's logic in steps of `dt` game steps
and keeps the game's own step whole at each whole time (docs/delta-time.md).
It is tested by running the same flight, the same scripted input applied
at the game's steps, twice: with the console's logic (the baseline) and
with logic steps of another length, each run logging what it is at each
game step and at each frame drawn. This compares the two logs. It knows no
game: a regular expression with named groups says how a line reads.

    dtcheck.py same BASE RUN --line REGEX
        The lines REGEX matches, keyed by its `step` group (the game step)
        and its `key` group if it has one (an actor's slot): identical in
        both logs at every key both have. Steps of 1 must give the console's
        game, state for state; so must shorter steps where nothing shared
        changes within a game step. Prints the first difference.

    dtcheck.py same BASE RUN --line REGEX --each
        The same, and for each key whose lines differ, its first step that
        does, with the words of the line that differ there (`y=-17114` and
        `y=-17200`), the keys in the order they go apart. Against a trace
        of the console's own game (docs/console-traces.md) this says what
        went apart first, and what followed.

    dtcheck.py bounds BASE RUN --line REGEX --bound NAME=LIMIT ... [--wrap NAME=N ...]
        The numbers in the named groups within bounds of the baseline's at
        every key both logs have. NAME is a group, or several joined by
        commas, a vector (`x,y,z`: the distance). LIMIT is a number (the
        difference), N% (of the baseline's value, or the vector's length)
        or Nsteps (N times the baseline's change of it from the step before:
        a place within 12 steps of its flight). --wrap gives a group's
        period (4096 angle units a turn): differences the short way.

    dtcheck.py smooth RUN --frame REGEX --step REGEX --vector NAMES
                     [--share 1.1] [--slack 0] [--spike 3] [--cut D] [--parts N] [--wrap NAME=N ...]
        How evenly a thing drawn moves from frame to frame. --frame matches
        a frame drawn, with its time in game steps (a `time` group; or a
        `step` group and a `part` group, the part of the game step of
        --parts), --step the thing at each game step (a `step` group); both
        have the groups --vector names. Each frame's move is compared with
        its time's share of the most the thing moved in a game step around
        then (the game step it lies in and the two beside it): the ratio
        should be no more than about 1 (--share, plus --slack in the
        vector's units). A frame whose move is more than --spike times the
        frames' on either side stood and then caught up. Moves of --cut or
        more in a game step (the game's own cuts) are left out, and so are
        frames whose time does not go on (a frame drawn again). Prints the
        largest ratio and the frames past the bounds.

    dtcheck.py steps --rate R [TIMES]
        How the display's frame times (seconds, one a line; or none: a
        second of frames on time) are made logic steps by the rules of
        docs/delta-time.md, "The display's own steps", and what the steps
        add up to.

Each exits 1 when a check fails. As a module: Clock (the clock, exact, for
a port's tests to work out what its own should say), frame_step(seconds,
rate), keyed(text, regex), same(base, run), each(base, run), bounds(base,
run, limits, wraps), smooth(frames, steps, names, ...) return what they print.
"""
import argparse
import math
import re
import sys
from fractions import Fraction


# ------------------------------------------------------------------ the clock

class Clock:
    """The logic's clock: the time in game steps, whole and a fraction.

    A logic step of dt (a Fraction) covers [t, t + dt). begin() says how
    many game steps it completes (the whole times in (t, t + dt]): the
    game's own step runs once for each, so a count the game keeps is the
    whole part of its time. crossed() and every() are the game's own tests
    of a count, `count == n` and `(count + offset) % period == 0`, asked of
    the times the step covers: each true in one step whatever the steps'
    length, and the game's own with dt 1.

    It is exact (Fractions). A port's clock in whole numbers keeps the
    fraction in parts of the step's denominator and, when that changes,
    puts it in the new parts rounded up but short of the next whole time,
    so that it never goes back (docs/delta-time.md)."""

    def __init__(self):
        self.t = Fraction(0)
        self.dt = Fraction(1)
        self.stepping = False

    def begin(self, dt):
        if self.stepping:
            self.end()
        self.dt = Fraction(dt)
        if self.dt <= 0:
            raise ValueError("a step of no length")
        self.stepping = True
        return math.floor(self.t + self.dt) - math.floor(self.t)

    def end(self):
        if self.stepping:
            self.t += self.dt
            self.stepping = False

    def fraction(self):
        """The part of a game step the clock is at, once the step under way
        has ended."""
        end = self.t + (self.dt if self.stepping else 0)
        return end - math.floor(end)

    def _span(self, count):
        a = count + (self.t - math.floor(self.t))
        return a, a + (self.dt if self.stepping else 0)

    def crossed(self, count, n):
        a, b = self._span(count)
        return a <= n < b

    def every(self, count, period, offset=0):
        if period < 1:
            return 0
        a, b = self._span(count)
        return math.ceil((b + offset) / period) - math.ceil((a + offset) / period)


ON_TIME, MEASURED, WAIT, CAPPED, SHORTEST = "on time", "measured", "wait", "capped", "shortest"
FRAME_KINDS = (ON_TIME, MEASURED, WAIT, CAPPED, SHORTEST)


def frame_step(seconds, rate, steps_per_second=30, parts=64, shortest=32, near=0.1, longest=4):
    """The logic step, in game steps (a Fraction), that a frame of the
    display's that took `seconds` makes at `rate` frames a second, and what
    it was taken as:

    - within `near` of the display's period: on time, exactly one frame of
      the display's, so that the steps add up to game steps over a whole
      number of frames;
    - otherwise its time, in parts of 1/(rate * `parts`) of a game step
      (an on-time frame is 30 * `parts` of them);
    - longer than a game step, up to `longest`: capped, one game step (the
      game slows; a frame never runs several game steps to catch up);
    - longer than `longest` game steps, or no time: a wait, one frame;
    - shorter than 1/`shortest` of a game step: that."""
    rate = rate if rate > 0 else 60
    period = 1 / rate
    den = rate * parts
    whole = steps_per_second * parts   # a frame of the display's, in 1/den game steps
    if seconds <= 0 or seconds > longest / steps_per_second:
        num, kind = whole, WAIT
    elif period * (1 - near) < seconds < period * (1 + near):
        num, kind = whole, ON_TIME
    else:
        num, kind = int(seconds * steps_per_second * den + 0.5), MEASURED
    if num > den:
        num = den
        if kind == MEASURED:
            kind = CAPPED
    if num < den // shortest:
        num, kind = den // shortest, SHORTEST
    return Fraction(num, den), kind


# ------------------------------------------------------------------ logs

def keyed(text, regex):
    """{(step, key): match's groupdict with "line"} of the lines regex
    matches (the key "" when it has no `key` group), the line without the
    spaces at its end (an emulator's print adds one); the last line wins."""
    rx = re.compile(regex)
    if "step" not in rx.groupindex:
        raise SystemExit("dtcheck.py: the regular expression needs a (?P<step>...) group")
    out = {}
    for m in rx.finditer(text):
        d = m.groupdict()
        d["line"] = m.group(0).rstrip()
        out[(int(d["step"]), d.get("key") or "")] = d
    return out


def same(base, run):
    """(failures, measured): the lines of two keyed logs at the keys both
    have, which must be the same."""
    both = sorted(set(base) & set(run))
    differ = [k for k in both if base[k]["line"] != run[k]["line"]]
    failures = []
    if not both:
        failures.append("no step in both logs")
    if differ:
        k = differ[0]
        failures.append("%d of %d lines differ; the first at step %d%s:\n  base %s\n  run  %s"
                        % (len(differ), len(both), k[0], " (%s)" % k[1] if k[1] else "",
                           base[k]["line"], run[k]["line"]))
    return failures, {"lines": len(both), "differ": len(differ),
                      "only_base": len(set(base) - set(run)), "only_run": len(set(run) - set(base))}


def each(base, run):
    """[(step, key, [(base word, run word), ...])]: for each key whose lines
    differ at a step both logs have, the first such step and the words
    (whitespace-separated, in order) that differ there; by step, then key."""
    first = {}
    for k in sorted(set(base) & set(run)):
        if k[1] in first or base[k]["line"] == run[k]["line"]:
            continue
        a, b = base[k]["line"].split(), run[k]["line"].split()
        words = [(x, y) for x, y in zip(a, b) if x != y]
        if len(a) != len(b):
            words.append((" ".join(a[len(b):]) or "(end)", " ".join(b[len(a):]) or "(end)"))
        first[k[1]] = (k[0], k[1], words)
    return sorted(first.values(), key=lambda t: (t[0], t[1]))


def _num(v):
    return float(v) if v is not None else None


def _diff(a, b, wrap):
    d = a - b
    if wrap:
        d -= wrap * math.floor(d / wrap + 0.5)
    return d


def _vector(d, names):
    return [_num(d[n]) for n in names]


def _apart(a, b, names, wraps):
    return math.sqrt(sum(_diff(x, y, wraps.get(n)) ** 2 for x, y, n in zip(a, b, names)))


def parse_limit(text):
    """("abs" | "rel" | "steps", value) from 12, 2% or 12steps."""
    t = text.strip()
    if t.endswith("%"):
        return "rel", float(t[:-1]) / 100
    if t.endswith("steps"):
        return "steps", float(t[:-5])
    return "abs", float(t)


def bounds(base, run, limits, wraps=None):
    """(failures, measured): {name: (kind, value)} of limits, a name being a
    group or groups joined by commas; at each key both logs have, the
    run's within the limit of the baseline's. measured: the most each was
    off, and where."""
    wraps = wraps or {}
    failures, measured = [], {}
    both = sorted(set(base) & set(run))
    for name, (kind, value) in limits.items():
        names = name.split(",")
        worst, at, over = 0.0, None, 0
        for k in both:
            b, r = _vector(base[k], names), _vector(run[k], names)
            if None in b or None in r:
                continue
            off = _apart(r, b, names, wraps)
            if kind == "abs":
                allowed = value
            elif kind == "rel":
                allowed = value * math.sqrt(sum(x * x for x in b))
            else:
                before = base.get((k[0] - 1, k[1]))
                if before is None:
                    continue
                allowed = value * _apart(b, _vector(before, names), names, wraps)
            if off > allowed + 1e-9:
                over += 1
                if over == 1:
                    failures.append("%s at step %d%s: off by %g, more than %g (%s %g)"
                                    % (name, k[0], " (%s)" % k[1] if k[1] else "", off, allowed, kind, value))
            if off >= worst:
                worst, at = off, k
        if over > 1:
            failures[-1] += "; %d steps in all" % over
        measured[name] = {"most": worst, "at": at, "over": over}
    if not both:
        failures.append("no step in both logs")
    return failures, measured


def frame_times(frames, parts=None):
    """[(time, groupdict)] of frame matches: a `time` group, or `step` and
    `part` of `parts`."""
    out = []
    for d in frames:
        if d.get("time") is not None:
            t = float(d["time"])
        elif d.get("part") is not None and parts:
            t = int(d["step"]) + int(d["part"]) / parts
        else:
            raise SystemExit("dtcheck.py: a frame needs a (?P<time>...) group, or step and part with --parts")
        out.append((t, d))
    return out


def smooth(frames, steps, names, share=1.1, slack=0.0, spike=3.0, cut=None, wraps=None):
    """(failures, measured) for one thing drawn: frames [(time, groupdict)]
    in the order drawn, steps {game step: groupdict} as the game step left
    it; names, the groups of its place (or angles)."""
    wraps = wraps or {}
    places = {n: _vector(d, names) for n, d in steps.items()}
    step_move = {}
    for n, p in places.items():
        if n + 1 in places:
            m = _apart(places[n + 1], p, names, wraps)
            step_move[n] = None if cut is not None and m >= cut else m
    moves = []   # (time, dt, move, ratio)
    back = []
    last = None
    for t, d in frames:
        p = _vector(d, names)
        if last is not None:
            lt, lp = last
            if t < lt - 1e-9:
                back.append((lt, t))
            elif t > lt + 1e-9:
                n = math.floor(lt + 1e-9)
                around = [step_move.get(k) for k in (n - 1, n, n + 1) if k in step_move]
                move = _apart(p, lp, names, wraps)
                if around and None not in around and max(around) > 0:
                    moves.append((lt, t - lt, move, move / ((t - lt) * max(around)),
                                  (t - lt) * max(around)))
        last = (t, p)
    failures = []
    if back:
        failures.append("%d frames' times go back; the first from %g to %g" % (len(back), back[0][0], back[0][1]))
    over = [m for m in moves if m[2] > share * m[4] + slack + 1e-9]
    if over:
        m = max(over, key=lambda m: m[3])
        failures.append("%d frames move more than %g of their share of a game step's move; the most %.2f "
                        "at time %g" % (len(over), share, m[3], m[0]))
    spikes = []
    for i in range(1, len(moves) - 1):
        a, b, c = moves[i - 1][2], moves[i][2], moves[i + 1][2]
        if b > slack and b > spike * max(a, c) and moves[i][1] <= moves[i - 1][1] * 2 and moves[i][1] <= moves[i + 1][1] * 2:
            spikes.append(moves[i])
    if spikes:
        failures.append("%d frames stood and caught up (a move past %g times the frames' on either side); "
                        "the first at time %g" % (len(spikes), spike, spikes[0][0]))
    ratios = sorted(m[3] for m in moves)
    measured = {"frames": len(moves), "most": ratios[-1] if ratios else 0.0,
                "p99": ratios[int(len(ratios) * 0.99)] if ratios else 0.0,
                "over": len(over), "spikes": len(spikes), "back": len(back)}
    if not moves:
        failures.append("no frame moved within a game step that moved: nothing to tell")
    return failures, measured


# ------------------------------------------------------------------ main

def _pairs(items, what):
    out = {}
    for it in items or []:
        name, sep, value = it.partition("=")
        if not sep:
            raise SystemExit("dtcheck.py: %s wants NAME=VALUE, got %r" % (what, it))
        out[name] = value
    return out


def _read(path):
    with open(path, errors="replace") as f:
        return f.read()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="what", required=True)
    s = sub.add_parser("same", help="the lines at each game step identical")
    s.add_argument("base")
    s.add_argument("run")
    s.add_argument("--line", required=True)
    s.add_argument("--each", action="store_true", help="each key's first difference")
    b = sub.add_parser("bounds", help="numbers within bounds of the baseline's")
    b.add_argument("base")
    b.add_argument("run")
    b.add_argument("--line", required=True)
    b.add_argument("--bound", action="append", required=True, help="NAME=LIMIT: 12, 2%%, 12steps")
    b.add_argument("--wrap", action="append", help="NAME=PERIOD")
    m = sub.add_parser("smooth", help="frame-to-frame moves against the step's share")
    m.add_argument("run")
    m.add_argument("--frame", required=True)
    m.add_argument("--step", required=True)
    m.add_argument("--vector", required=True, help="the groups of the place, x,y,z")
    m.add_argument("--share", type=float, default=1.1)
    m.add_argument("--slack", type=float, default=0.0)
    m.add_argument("--spike", type=float, default=3.0)
    m.add_argument("--cut", type=float)
    m.add_argument("--parts", type=int)
    m.add_argument("--wrap", action="append")
    m.add_argument("--key", help="only the lines whose key group is this")
    t = sub.add_parser("steps", help="the display's frame times as logic steps")
    t.add_argument("--rate", type=int, required=True)
    t.add_argument("times", nargs="?")
    a = ap.parse_args(argv)

    if a.what == "steps":
        times = ([float(x) for x in _read(a.times).split()] if a.times else [1 / a.rate] * a.rate)
        kinds = dict.fromkeys(FRAME_KINDS, 0)
        clock, games = Clock(), 0
        steps = []
        for sec in times:
            dt, kind = frame_step(sec, a.rate)
            kinds[kind] += 1
            games += clock.begin(dt)
            clock.end()
            steps.append(dt)
        print("%d frames: %s; steps from %s to %s; %s game steps (%d completed), %.3f s of the game's time "
              "for %.3f s of the display's" % (
                  len(times), ", ".join("%s %d" % kv for kv in kinds.items() if kv[1]),
                  min(steps), max(steps), clock.t, games, float(clock.t) / 30, sum(times)))
        return 0

    if a.what == "smooth":
        text = _read(a.run)
        frames = [d for d in (dict(m.groupdict(), line=m.group(0)) for m in re.finditer(a.frame, text))
                  if not a.key or d.get("key") == a.key]
        steps = {k[0]: d for k, d in keyed(text, a.step).items() if not a.key or k[1] == a.key}
        failures, got = smooth(frame_times(frames, a.parts), steps, a.vector.split(","), a.share, a.slack,
                               a.spike, a.cut, {k: float(v) for k, v in _pairs(a.wrap, "--wrap").items()})
        print("smooth: %d frames; the most move of a frame, of its share: %.2f (99th percentile %.2f); "
              "past %g: %d, stood and caught up: %d" % (got["frames"], got["most"], got["p99"], a.share,
                                                       got["over"], got["spikes"]))
    else:
        base, run = keyed(_read(a.base), a.line), keyed(_read(a.run), a.line)
        if a.what == "same":
            failures, got = same(base, run)
            print("same: %d lines at the steps both logs have, %d differ (%d only in the baseline, %d only "
                  "in the run)" % (got["lines"], got["differ"], got["only_base"], got["only_run"]))
            if a.each:
                apart = each(base, run)
                keys = len({k[1] for k in set(base) & set(run)})
                print("each: %d of %d keys go apart" % (len(apart), keys))
                for step, key, words in apart:
                    print("  step %d%s: %s" % (step, " %s" % key if key else "",
                                               ", ".join("%s / %s" % w for w in words)))
        else:
            given = _pairs(a.bound, "--bound")
            limits = {k: parse_limit(v) for k, v in given.items()}
            failures, got = bounds(base, run, limits, {k: float(v) for k, v in _pairs(a.wrap, "--wrap").items()})
            for name, g in got.items():
                print("bounds: %s off by at most %g%s; %d steps past %s" % (
                    name, g["most"], " (step %d)" % g["at"][0] if g["at"] else "", g["over"], given[name]))
    for f in failures:
        print("dtcheck: " + f)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
