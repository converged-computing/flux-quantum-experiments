#!/usr/bin/env python3
"""Plot the Fluence busy-ness sweep: pod-seconds held, baseline vs coscheduled.

Every trial contributes one dot per arm, both arms having replayed the SAME
sampled queue depth. The baseline gang holds every pod through the vendor
wait, so it climbs with busy-ness; the coscheduled gang holds one scout pod,
so it stays nearly flat. The widening gap is the saving. Means with 95%
bootstrap CIs are overlaid per arm, medians as ticks. Same palette and
layout as ../busyness/scripts/plot.py, so the two figures read side by side.

    python3 scripts/plot.py results -o results/held-vs-busyness.png
"""

import argparse
import os
import random
import statistics
import sys

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from analyze import LEVEL_ORDER, read_arm  # noqa: E402

import glob  # noqa: E402

ARMS = [("baseline", "#257de0"), ("coscheduled", "#f47230")]
TEXT, MUTED, GRID = "#191919", "#666666", "#e3e3e3"


def boot_ci_mean(xs, n=10000, seed=7):
    if len(xs) < 2:
        return (None, None)
    rng = random.Random(seed)
    reps = sorted(statistics.fmean(rng.choices(xs, k=len(xs))) for _ in range(n))
    return (reps[int(0.025 * n)], reps[int(0.975 * n)])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("outdir")
    ap.add_argument("-o", "--output", default=None)
    args = ap.parse_args()
    out = args.output or os.path.join(args.outdir, "held-vs-busyness.png")

    held = {}  # (level, arm) -> [pod-seconds]
    for path in sorted(glob.glob(os.path.join(args.outdir, "raw", "*.json"))):
        name = os.path.basename(path)[: -len(".json")]
        level, _t, arm = name.rsplit("-", 2)
        rec = read_arm(path)
        if rec["ok"]:
            held.setdefault((level, arm), []).append(rec["held"])

    levels = sorted(
        {lv for lv, _ in held}, key=lambda l: LEVEL_ORDER.get(l, 99)
    )
    if not levels:
        sys.exit("nothing to plot in {}/raw".format(args.outdir))

    fig, ax = plt.subplots(figsize=(7.2, 4.4), dpi=160)
    rng = random.Random(11)
    for ai, (arm, color) in enumerate(ARMS):
        offs = -0.17 + 0.34 * ai
        for xi, level in enumerate(levels):
            xs = held.get((level, arm), [])
            if not xs:
                continue
            jx = [xi + offs + rng.uniform(-0.06, 0.06) for _ in xs]
            ax.plot(jx, xs, "o", ms=3.2, color=color, alpha=0.35, mew=0)
            mean = statistics.fmean(xs)
            lo, hi = boot_ci_mean(xs)
            if lo is not None:
                ax.plot(
                    [xi + offs, xi + offs], [lo, hi], "-", color=color, lw=1.6
                )
            ax.plot(
                [xi + offs], [mean], "D", ms=6, color=color, mec="white", mew=0.8,
                label=arm if xi == 0 else None,
            )
            ax.plot(
                [xi + offs - 0.09, xi + offs + 0.09],
                [statistics.median(xs)] * 2,
                "-", color=color, lw=1.1, alpha=0.9,
            )
    ax.set_xticks(range(len(levels)))
    ax.set_xticklabels(levels, color=TEXT)
    ax.set_xlabel("busy-ness level (draws from the measured distribution)",
                  color=TEXT)
    ax.set_ylabel("pod-seconds held per gang", color=TEXT)
    ax.set_yscale("log")
    ax.grid(axis="y", color=GRID, lw=0.7)
    ax.tick_params(colors=MUTED)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    for s in ("left", "bottom"):
        ax.spines[s].set_color(GRID)
    ax.legend(frameon=False, loc="upper left", fontsize=9)
    ax.set_title(
        "Fluence: pod-seconds held vs sampled busy-ness (paired draws)",
        color=TEXT, fontsize=11,
    )
    fig.tight_layout()
    fig.savefig(out)
    print("wrote", out)


if __name__ == "__main__":
    main()
