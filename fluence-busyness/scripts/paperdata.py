#!/usr/bin/env python3
"""Emit the paper's pgfplots data files for the Fluence busy-ness figure.

Twin of the Flux figure's busy-dots-*/busy-means-* files, same format:

    fb-busy-dots-base.dat / fb-busy-dots-cos.dat     x held      (jittered x)
    fb-busy-means-base.dat / fb-busy-means-cos.dat   x mean lo hi
                                                     (lo/hi are CI deltas)

Also prints the per-arm, per-level means the running text and caption quote.

    python3 scripts/paperdata.py results /tmp/paper-isc/data
"""

import glob
import os
import random
import statistics
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from analyze import LEVEL_ORDER, read_arm  # noqa: E402

ARMS = {"baseline": ("base", -0.17), "coscheduled": ("cos", 0.17)}


def boot_ci_mean(xs, n=10000, seed=7):
    rng = random.Random(seed)
    reps = sorted(statistics.fmean(rng.choices(xs, k=len(xs))) for _ in range(n))
    return reps[int(0.025 * n)], reps[int(0.975 * n)]


def main(outdir, datdir):
    held = {}  # (level, arm) -> [pod-seconds]
    for path in sorted(glob.glob(os.path.join(outdir, "raw", "*.json"))):
        level, _t, arm = os.path.basename(path)[: -len(".json")].rsplit("-", 2)
        rec = read_arm(path)
        if rec["ok"]:
            held.setdefault((level, arm), []).append(rec["held"])

    levels = sorted({lv for lv, _ in held}, key=lambda l: LEVEL_ORDER.get(l, 99))
    rng = random.Random(11)
    for arm, (tag, offs) in ARMS.items():
        dots = ["x held"]
        means = ["x mean lo hi"]
        for xi, level in enumerate(levels):
            xs = held.get((level, arm), [])
            if not xs:
                continue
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
            ("fb-busy-dots-{}.dat".format(tag), dots),
            ("fb-busy-means-{}.dat".format(tag), means),
        ):
            with open(os.path.join(datdir, name), "w") as f:
                f.write("\n".join(rows) + "\n")
            print("wrote", os.path.join(datdir, name))

    print("\nper-arm means (pod-seconds held per gang):")
    for level in levels:
        line = ["  {:<6}".format(level)]
        for arm in ("baseline", "coscheduled"):
            xs = held.get((level, arm), [])
            line.append(
                "{}: mean {:7.1f} median {:7.1f} n={}".format(
                    arm[:4], statistics.fmean(xs), statistics.median(xs), len(xs)
                )
            )
        print(" | ".join(line))


if __name__ == "__main__":
    main(
        sys.argv[1] if len(sys.argv) > 1 else "results",
        sys.argv[2] if len(sys.argv) > 2 else "results",
    )
