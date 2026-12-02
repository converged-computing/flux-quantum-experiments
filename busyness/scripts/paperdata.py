#!/usr/bin/env python3
"""Emit the paper's pgfplots data files for the Flux contention figure.

Same format the paper's fig:busyness already reads (and the twin of the
Fluence panel, which inlines its tables instead):

    busy-dots-base.dat / busy-dots-cos.dat     x held      (jittered x)
    busy-means-base.dat / busy-means-cos.dat   x mean lo hi
                                               (lo/hi are CI deltas)

The metric is held core-seconds per trial, the same arithmetic as
analyze.py and plot.py (coscheduled includes the scout's span). Also
prints the per-arm, per-level numbers the running text quotes.

    python3 scripts/paperdata.py results ../figures/out
"""

import csv
import glob
import os
import random
import statistics
import sys

LEVEL_ORDER = {"idle": 0, "today": 1, "x2": 2, "x5": 5, "x10": 10}
ARMS = {"baseline": ("base", -0.17), "coscheduled": ("cos", 0.17)}


def f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def held_per_trial(result_dir):
    """level -> {"baseline": [core-s], "coscheduled": [core-s]}, pairs only,
    same arithmetic as analyze.py and plot.py (cosched includes the scout)."""
    rows = []
    for p in sorted(glob.glob(os.path.join(result_dir, "*.csv"))):
        with open(p) as fh:
            rows.extend(csv.DictReader(fh))
    pairs = {}
    for r in rows:
        pairs.setdefault((r["level"], r["trial"], r["depth"]), {})[r["arm"]] = r
    out = {}
    for (level, _t, _d), arms in pairs.items():
        b, c = arms.get("baseline"), arms.get("coscheduled")
        if not b or not c:
            continue
        vals = (f(b["finish"]), f(b["alloc"]), f(c["finish"]), f(c["alloc"]))
        if b["timedout"] == "1" or c["timedout"] == "1" or None in vals:
            continue
        size = float(b["size"])
        span = (f(c["scout_finish"]) or 0) - (f(c["scout_start"]) or 0)
        held = out.setdefault(level, {"baseline": [], "coscheduled": []})
        held["baseline"].append(size * (vals[0] - vals[1]))
        held["coscheduled"].append(size * (vals[2] - vals[3]) + max(span, 0))
    return out


def boot_ci_mean(xs, n=10000, seed=7):
    rng = random.Random(seed)
    reps = sorted(statistics.mean(rng.choices(xs, k=len(xs))) for _ in range(n))
    return reps[int(0.025 * n)], reps[int(0.975 * n)]


def main(outdir, datdir):
    held = held_per_trial(outdir)
    levels = sorted(held, key=lambda l: LEVEL_ORDER.get(l, 99))
    rng = random.Random(11)
    for arm, (tag, offs) in ARMS.items():
        dots = ["x held"]
        means = ["x mean lo hi"]
        for xi, level in enumerate(levels):
            xs = held[level][arm]
            for v in xs:
                dots.append(
                    "{:.3f} {:.2f}".format(xi + offs + rng.uniform(-0.06, 0.06), v)
                )
            mean = statistics.fmean(xs)
            lo, hi = boot_ci_mean(xs)
            means.append(
                "{:.2f} {:.2f} {:.2f} {:.2f}".format(
                    xi + offs, mean, mean - lo, hi - mean
                )
            )
        for name, rows in (
            ("busy-dots-{}.dat".format(tag), dots),
            ("busy-means-{}.dat".format(tag), means),
        ):
            with open(os.path.join(datdir, name), "w") as f:
                f.write("\n".join(rows) + "\n")
            print("wrote", os.path.join(datdir, name))

    print("\nper-arm (held core-seconds per trial):")
    for level in levels:
        line = ["  {:<6}".format(level)]
        for arm in ("baseline", "coscheduled"):
            xs = held[level][arm]
            line.append(
                "{}: mean {:7.1f} median {:7.1f} n={}".format(
                    arm[:4], statistics.fmean(xs), statistics.median(xs), len(xs)
                )
            )
        print(" | ".join(line))


if __name__ == "__main__":
    main(
        sys.argv[1] if len(sys.argv) > 1 else "results",
        sys.argv[2] if len(sys.argv) > 2 else "../figures/out",
    )
