#!/usr/bin/env python3
"""The Kubernetes figure: gang placement, then the contention replay.

    ./fig-fluence.py --braket ../../quantum-braket \\
        --tikz out/fluence.tex --svg out/fluence.svg

Reads, and never writes, two experiments:

  (a) <braket>/experiments/4-group/results/contention.csv
      18 gangs per scheduler (3 applications x sizes 1, 2, 4, x2 reps) run
      under contention. Panel (a) plots median worker idle node-seconds per
      gang against gang size, which is the quantity the cluster pays when a
      gang is placed a pod at a time. The median, not the mean: at size 2
      one default gang of six idled 93 node-seconds and the other five
      idled 0 or 1, so the mean reports a separation that is one gang.

  (b) ../fluence-busyness/results/raw/*.json
      The contention replay: 20 trials x 5 levels x 2 arms, both arms
      Fluence-scheduled gangs of four replaying the same committed draw
      (seed 20261128, the draws of the Flux sweep). Panel (b) plots idle
      core-seconds per gang: for every pod, the span the kubelet reports
      minus the classical work its command actually did (parsed from the
      command itself), summed over the gang. One busybox pod stands in
      for a one-core worker, so pod idle time is core idle time. The
      baseline arm holds all four pods through the simulated vendor wait;
      the coscheduled arm exposes only the scout. Log y: the levels span
      two orders of magnitude by construction.

The metric is the same in both panels -- time the gang's pods sat
allocated and not working -- in node-seconds for (a), core-seconds for
(b). Means with 95% bootstrap CIs in (b) because the replay's long tail
is the result; medians in (a) because n=6 per cell.

The TikZ output is pgfplots, deliberately the same axis options, fonts,
grid, and palette as the paper's Flux replay figure (fig:busyness), so
the two figures read as one family. The tables are inlined (row sep=\\)
so the paper needs no data files: \\input the file inside a figure*.
"""

import argparse
import csv
import glob
import json
import math
import os
import random
import re
import statistics
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(_HERE), "queues", "scripts"))
sys.path.insert(0, os.path.join(os.path.dirname(_HERE), "fluence-busyness",
                                "scripts"))
import svg  # noqa: E402
from analyze import LEVEL_ORDER, pod_span  # noqa: E402  (fluence-busyness)

# the paper's arm colours (same palette as fig:busyness): the arm without
# the mechanism blue, the arm with it orange
DEFAULT_C = "#257DE0"
FLUENCE_C = "#F47230"
ARMS = [("default", "default", DEFAULT_C),
        ("fluence", "Fluence", FLUENCE_C)]
ARMS_B = [("baseline", "baseline", DEFAULT_C),
          ("coscheduled", "coscheduled", FLUENCE_C)]
# What belongs in a figure is the data. The run totals and the arm-to-arm
# ratios are sentences, and they are better sentences in the Results; the
# panel titles only repeated the y-axis labels. All three are gone from the
# drawing, so the numbers printed below are what the prose should carry.
SIZES_A = [1, 2, 4]
# Size 1 is run and reported, but not drawn. A gang of one is one pod, and
# worker idle sums the wait of each member for the last member to come up,
# so with a single member it is identically zero: all 12 runs are 0 and no
# scheduler could make them anything else. Drawing an identity costs a
# third of the panel for two invisible bars. The control's real content is
# on another metric (median pending 80s default against 60s Fluence).
PLOT_A = [2, 4]

# the classical work a pod did, read off its own command ("... working;
# sleep 5"): subtracted from its span so the panel shows idle, not
# occupancy. The scout and the baseline's submitter match nothing and
# contribute their whole span, which is the point: they only wait.
WORK_RE = re.compile(r"working; sleep ([0-9.]+)")

# the plan files call the as-measured level "today"; the paper calls it
# "current". Display name only -- filenames and keys keep "today".
LABEL_B = {"today": "current"}


def drawn_a(a):
    """Panel (a) restricted to the sizes worth drawing."""
    keep = [i for i, s in enumerate(SIZES_A) if s in PLOT_A]
    return ([SIZES_A[i] for i in keep],
            {arm: [a[arm][i] for i in keep] for arm in a})


def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def panel_a(root):
    """Median worker idle node-seconds per gang, by gang size and scheduler."""
    path = os.path.join(root, "experiments", "4-group", "results",
                        "contention.csv")
    rows = list(csv.DictReader(open(path)))
    out, totals, by_size = {}, {}, {}
    for arm, _label, _c in ARMS:
        mine = [r for r in rows if r["scheduler"] == arm]
        totals[arm] = sum(num(r["worker_idle_node_s"]) or 0 for r in mine)
        out[arm], by_size[arm] = [], []
        for size in SIZES_A:
            same = [r for r in mine if int(r["size"]) == size]
            vals = [v for v in (num(r["worker_idle_node_s"]) for r in same)
                    if v is not None]
            runt = [v for v in (num(r["apprun_s"]) for r in same)
                    if v is not None]
            # n = 6 per cell (three applications, two reps), so the whisker is
            # the observed range. An SD over six points invites a reader to
            # imagine a distribution we did not sample.
            out[arm].append({
                "med": statistics.median(vals) if vals else 0.0,
                "mean": statistics.mean(vals) if vals else 0.0,
                "lo": min(vals) if vals else 0.0,
                "hi": max(vals) if vals else 0.0,
                "n": len(vals),
            })
            cell = {"total": sum(vals),
                    "apprun": statistics.median(runt) if runt else 0.0}
            # run_s (whole gang up -> done) is the application's own runtime;
            # apprun_s starts at the first rank and so carries the assembly
            # wait with it. The "no difference in run time" claim is run_s.
            for key, name in (("run_s", "run"), ("pending_s", "pending")):
                got = [v for v in (num(r[key]) for r in same) if v is not None]
                cell[name] = statistics.median(got) if got else 0.0
            by_size[arm].append(cell)
    return out, totals, by_size, len(rows)


def boot_ci_mean(xs, n=10000, seed=7):
    rng = random.Random(seed)
    reps = sorted(statistics.fmean(rng.choices(xs, k=len(xs))) for _ in range(n))
    return reps[int(0.025 * n)], reps[int(0.975 * n)]


def gang_idle(path):
    """One raw arm JSON -> (idle core-seconds, every pod Succeeded)."""
    with open(path) as f:
        pods = json.load(f).get("items", [])
    idle, ok = 0.0, bool(pods)
    for pod in pods:
        span = pod_span(pod)
        if span is None:
            return None, False
        start, end, succeeded = span
        ok = ok and succeeded
        cmd = " ".join(pod["spec"]["containers"][0].get("command") or [])
        m = WORK_RE.search(cmd)
        idle += max(0.0, (end - start) - (float(m.group(1)) if m else 0.0))
    return idle, ok


def read_meta(results):
    """(level, trial) -> (extra idle seconds the record carries, gang size).
    experiment.sh executes the mock queue at meta's "service" and "overhead"
    and records the trial at "report_service" and "report_overhead" (the
    plan's drawn empty-queue cost): the difference is deterministic
    mock-queue time, charged to whoever sat through it, the whole gang for
    the baseline and the scout pod for coscheduling. Runs that predate
    meta.csv get no addition."""
    import csv

    extras = {}
    try:
        with open(os.path.join(results, "meta.csv")) as f:
            for row in csv.DictReader(f):
                s = float(row["service"])
                r = float(row.get("report_service") or row["service"])
                o = float(row["overhead"])
                ro = float(row.get("report_overhead") or row["overhead"])
                extras[(row["level"], int(row["trial"]))] = (
                    (r - s) * float(row["depth"]) + (ro - o),
                    int(row["size"]),
                )
    except OSError:
        pass
    return extras


def panel_b(results):
    """Idle core-seconds per gang, per level and arm, trials paired."""
    per = {}   # (level, arm) -> {trial: idle}
    censored = 0
    extras = read_meta(results)
    for path in sorted(glob.glob(os.path.join(results, "raw", "*.json"))):
        level, trial, arm = os.path.basename(path)[: -len(".json")].rsplit(
            "-", 2)
        idle, ok = gang_idle(path)
        if not ok:
            censored += 1
            continue
        extra, size = extras.get((level, int(trial.lstrip("t"))), (0.0, 0))
        idle += size * extra if arm == "baseline" else extra
        per.setdefault((level, arm), {})[trial] = idle
    levels = sorted({lv for lv, _ in per},
                    key=lambda l: LEVEL_ORDER.get(l, 99))
    dots, stats = {}, {}
    for arm, _label, _c in ARMS_B:
        for level in levels:
            xs = sorted(per.get((level, arm), {}).values())
            mean = statistics.fmean(xs)
            lo, hi = boot_ci_mean(xs)
            dots[(level, arm)] = xs
            stats[(level, arm)] = {"mean": mean, "lo": lo, "hi": hi,
                                   "med": statistics.median(xs), "n": len(xs)}
    saved = {}
    for level in levels:
        base = per.get((level, "baseline"), {})
        cos = per.get((level, "coscheduled"), {})
        diff = [base[t] - cos[t] for t in base if t in cos]
        saved[level] = {"mean": statistics.fmean(diff),
                        "med": statistics.median(diff), "n": len(diff)}
    return levels, dots, stats, saved, censored


def nice_top(v):
    """A round axis maximum at or above v."""
    for step in (1, 2, 5, 10, 20, 25, 50, 100, 150, 200, 250, 500):
        if v <= step:
            return float(step)
    return float(int(v / 100 + 1) * 100)


def log_range(dots):
    """(lo decade exponent, top as a log10 float) with 15% headroom.

    The top is not rounded up to a full decade: the x10 tail ends a
    little over 1000 and an axis to 10000 would park the whole panel in
    its bottom two-thirds.
    """
    vals = [v for xs in dots.values() for v in xs if v > 0]
    return (int(math.floor(math.log10(min(vals)))),
            math.log10(max(vals) * 1.15))


# ---------------------------------------------------------------- SVG ----
def render_svg(a, totals, levels, dots, stats, path, width=600):
    height = 230
    c = svg.Canvas(width, height)
    pw, ph = 218, 132
    ax, ay = 54, 58
    bx, by = 356, 58

    def frame(x, y, title, ylabel):
        c.text(x - 36, y - 24, title, size=11, weight="bold")
        c.text(x - 36, y - 11, ylabel, size=9, color="#555")
        c.line(x, y + ph, x + pw, y + ph, color="#888", width=1)
        c.line(x, y, x, y + ph, color="#888", width=1)

    def xcats(x, y, xs, xlabel):
        for i, s in enumerate(xs):
            px = x + (i + 0.5) * pw / len(xs)
            c.text(px, y + ph + 13, str(s), size=9, anchor="middle")
        c.text(x + pw / 2, y + ph + 27, xlabel, size=9, anchor="middle",
               color="#555")

    # (a) grouped bars, linear y
    xs_a, a = drawn_a(a)
    top_a = nice_top(max(d["hi"] for v in a.values() for d in v))
    frame(ax, ay, "(a)", "worker idle per gang, node-seconds")
    for i in range(5):
        gy = ay + ph - i * ph / 4.0
        c.line(ax, gy, ax + pw, gy, color="#ececec", width=1)
        c.text(ax - 6, gy + 3, "{:g}".format(top_a * i / 4.0), size=8,
               anchor="end", color="#555")
    xcats(ax, ay, xs_a, "gang size (nodes)")
    slot = pw / float(len(xs_a))
    bw = slot * 0.3
    for j, (arm, label, col) in enumerate(ARMS):
        for i, d in enumerate(a[arm]):
            v, h = d["med"], d["med"] / top_a * ph
            px = ax + i * slot + slot / 2 + (j - 1) * bw
            c.rect(px, ay + ph - h, bw, h, col,
                   title="{} size {}: median {:.1f}, range {:.1f}-{:.1f} "
                         "node-s (n={})".format(label, xs_a[i], v,
                                                d["lo"], d["hi"], d["n"]))
            if d["hi"] > d["lo"]:
                mx, ylo = px + bw / 2, ay + ph - d["lo"] / top_a * ph
                yhi = ay + ph - d["hi"] / top_a * ph
                c.line(mx, yhi, mx, ylo, color="#444", width=1)
                for yy in (yhi, ylo):
                    c.line(mx - 2.5, yy, mx + 2.5, yy, color="#444", width=1)
            if v > 0:
                c.text(px + bw / 2, ay + ph - d["hi"] / top_a * ph - 4,
                       "{:.0f}".format(v), size=8, anchor="middle",
                       color="#333")

    # (b) the replay: dots + means, log y
    lo_e, hi_e = log_range(dots)
    frame(bx, by, "(b)", "idle per gang, core-seconds")
    xcats(bx, by, [LABEL_B.get(l, l) for l in levels],
          "delay scenario (scaling of measured Forte-1)")

    def py(v):
        f = (math.log10(max(v, 10.0 ** lo_e)) - lo_e) / float(hi_e - lo_e)
        return by + ph - f * ph

    for e in range(lo_e, int(math.floor(hi_e)) + 1):
        c.line(bx, py(10.0 ** e), bx + pw, py(10.0 ** e),
               color="#ececec", width=1)
        c.text(bx - 6, py(10.0 ** e) + 3, "{:g}".format(10.0 ** e),
               size=8, anchor="end", color="#555")
        for m in (2, 5):
            v = m * 10.0 ** e
            if math.log10(v) < hi_e:
                c.line(bx, py(v), bx + pw, py(v), color="#f6f6f6", width=1)
    slot = pw / float(len(levels))
    rng = random.Random(11)
    for arm, label, col in ARMS_B:
        offs = -0.17 if arm == "baseline" else 0.17
        for i, level in enumerate(levels):
            cx = bx + (i + 0.5) * slot + offs * slot
            for v in dots[(level, arm)]:
                c.circle(cx + rng.uniform(-0.06, 0.06) * slot, py(v), 1.6,
                         col, opacity=0.4)
            d = stats[(level, arm)]
            c.line(cx, py(d["hi"]), cx, py(d["lo"]), color=col, width=1.4)
            c.circle(cx, py(d["mean"]), 3, col)
        c.text(bx + 4, by + 10 + 11 * (arm == "coscheduled"), label,
               size=8, color=col)
    return c.save(path)


# ------------------------------------------------------- TikZ/pgfplots ----
def tikz(a, levels, dots, stats):
    """Both panels as pgfplots, the same style as fig:busyness.

    Sized for a figure* across both columns: (a) 0.34 and (b) 0.60 of
    \\textwidth with an \\hfill between, so together they fill the width
    at the document's own font sizes (no resizebox). No \\addplot+
    anywhere: the + merges the default colour cycle in, and its third
    entry paints mean markers brown.
    """
    L = []
    add = L.append
    add("% generated by figures/fig-fluence.py, do not edit")
    add("\\definecolor{armbase}{HTML}{257DE0}")
    add("\\definecolor{armcos}{HTML}{F47230}")

    # (a) grouped bars with range whiskers
    xs_a, a = drawn_a(a)
    top_a = nice_top(max(d["hi"] for v in a.values() for d in v))
    add("\\begin{tikzpicture}")
    add("\\begin{axis}[")
    add("    width=0.34\\textwidth, height=5.4cm,")
    add("    title={(a)}, title style={at={(0,1)}, anchor=south west, "
        "font=\\footnotesize\\bfseries},")
    add("    xtick={%s}, xmin=%d, xmax=%d,"
        % (",".join(str(s) for s in xs_a), xs_a[0] - 1, xs_a[-1] + 1))
    add("    ymin=0, ymax=%g," % top_a)
    add("    xlabel={gang size (nodes)},")
    add("    ylabel={worker idle per gang, node-seconds},")
    add("    legend style={draw=none, font=\\scriptsize, at={(0.02,0.98)}, "
        "anchor=north west},")
    add("    ymajorgrids, grid style={black!12},")
    add("    tick label style={font=\\scriptsize}, "
        "label style={font=\\footnotesize},")
    add("]")
    shifts = {"default": -6, "fluence": 6}
    for arm, label, _c in ARMS:
        col = "armbase" if arm == "default" else "armcos"
        add("\\addplot[ybar, bar width=11pt, bar shift=%dpt, fill=%s, "
            "draw=none," % (shifts[arm], col))
        add("    error bars/.cd, y dir=both, y explicit, "
            "error bar style={black!60, line width=0.5pt}]")
        add("    table [row sep=\\\\, x=x, y=med, y error plus=ep, "
            "y error minus=em] {%")
        add("x med ep em\\\\")
        for size, d in zip(xs_a, a[arm]):
            add("%d %.1f %.1f %.1f\\\\"
                % (size, d["med"], d["hi"] - d["med"], d["med"] - d["lo"]))
        add("};")
        add("\\addlegendentry{%s}" % label)
    # the medians as text above each whisker; the bar shift is explicit
    # above so these shifts are exact
    for arm, _label, _c in ARMS:
        for size, d in zip(xs_a, a[arm]):
            add("\\node[font=\\tiny, anchor=south, xshift=%dpt, yshift=1pt] "
                "at (axis cs:%d,%.1f) {%.0f};"
                % (shifts[arm], size, d["hi"], d["med"]))
    add("\\end{axis}")
    add("\\end{tikzpicture}%")
    add("\\hfill")

    # (b) the replay: dots + means with CIs, log y
    add("\\begin{tikzpicture}")
    add("\\begin{axis}[")
    add("    width=0.60\\textwidth, height=5.4cm,")
    add("    title={(b)}, title style={at={(0,1)}, anchor=south west, "
        "font=\\footnotesize\\bfseries},")
    add("    ymode=log,")
    add("    xtick={%s}," % ",".join(str(i) for i in range(len(levels))))
    add("    xticklabels={%s},"
        % ", ".join(LABEL_B.get(l, l) for l in levels))
    add("    xmin=-0.6, xmax=%.1f," % (len(levels) - 0.4))
    add("    xlabel={delay scenario (scaling of the measured Forte-1 "
        "distribution)},")
    add("    ylabel={idle per gang, core-seconds},")
    add("    legend style={draw=none, font=\\scriptsize, at={(0.02,0.98)}, "
        "anchor=north west},")
    add("    grid=major, grid style={black!12},")
    add("    tick label style={font=\\scriptsize}, "
        "label style={font=\\footnotesize},")
    add("]")
    rng = random.Random(11)
    jit = {}
    for arm, _label, _c in ARMS_B:
        offs = -0.17 if arm == "baseline" else 0.17
        for i, level in enumerate(levels):
            jit[(level, arm)] = [
                (i + offs + rng.uniform(-0.06, 0.06), v)
                for v in dots[(level, arm)]
            ]
    for arm, label, _c in ARMS_B:
        col = "armbase" if arm == "baseline" else "armcos"
        add("\\addplot[only marks, mark=*, mark size=1.1pt, opacity=0.45, "
            "color=%s]" % col)
        add("    table [row sep=\\\\, x=x, y=v] {%")
        add("x v\\\\")
        for level in levels:
            for x, v in jit[(level, arm)]:
                add("%.3f %.2f\\\\" % (x, v))
        add("};")
        add("\\addlegendentry{%s}" % label)
    for arm, _label, _c in ARMS_B:
        col = "armbase" if arm == "baseline" else "armcos"
        offs = -0.17 if arm == "baseline" else 0.17
        add("\\addplot[only marks, mark=*, mark size=2.6pt, color=%s," % col)
        add("    error bars/.cd, y dir=both, y explicit, "
            "error bar style={line width=1.1pt}]")
        add("    table [row sep=\\\\, x=x, y=mean, y error plus=hi, "
            "y error minus=lo] {%")
        add("x mean lo hi\\\\")
        for i, level in enumerate(levels):
            d = stats[(level, arm)]
            add("%.2f %.2f %.2f %.2f\\\\"
                % (i + offs, d["mean"], d["mean"] - d["lo"],
                   d["hi"] - d["mean"]))
        add("};")
    add("\\end{axis}")
    add("\\end{tikzpicture}")
    return "\n".join(L) + "\n"


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--braket", default="../../quantum-braket",
                    help="path to the quantum-braket repository (read only)")
    ap.add_argument("--busyness", default="../fluence-busyness/results",
                    help="fluence-busyness results directory (read only)")
    ap.add_argument("--tikz")
    ap.add_argument("--svg")
    args = ap.parse_args()

    root = os.path.abspath(args.braket)
    a, totals, by_size, n_a = panel_a(root)
    levels, dots, stats, saved, censored = panel_b(os.path.abspath(
        args.busyness))

    print("(a) {} gang records from 4-group/results/contention.csv".format(n_a))
    print("{:<10}{:>4}{:>21}{:>21}{:>14}{:>12}{:>12}".format(
        "size", "n", "default med [range]", "Fluence med [range]",
        "total node-s", "run_s d/f", "pending d/f"))
    for i, size in enumerate(SIZES_A):
        d, f = a["default"][i], a["fluence"][i]
        td, tf = by_size["default"][i], by_size["fluence"][i]
        print("{:<10}{:>4}{:>21}{:>21}{:>14}{:>12}{:>12}".format(
            "{}{}".format(size, "" if size in PLOT_A else "  (control)"),
            d["n"],
            "{:.0f} [{:.0f}-{:.0f}]".format(d["med"], d["lo"], d["hi"]),
            "{:.0f} [{:.0f}-{:.0f}]".format(f["med"], f["lo"], f["hi"]),
            "{:.0f} vs {:.0f}".format(td["total"], tf["total"]),
            "{:.0f} / {:.0f}".format(td["run"], tf["run"]),
            "{:.0f} / {:.0f}".format(td["pending"], tf["pending"])))
    print("{:<6}{:>4}{:>21.0f}{:>21.0f}   node-seconds in total".format(
        "all", n_a, totals["default"], totals["fluence"]))

    print("\n(b) contention replay, idle core-seconds per gang"
          " ({} censored)".format(censored))
    print("{:<8}{:>26}{:>28}{:>22}".format(
        "level", "baseline mean [CI] med", "coscheduled mean [CI] med",
        "saved mean / med (n)"))
    for level in levels:
        b = stats[(level, "baseline")]
        f = stats[(level, "coscheduled")]
        s = saved[level]
        print("{:<8}{:>26}{:>28}{:>22}".format(
            level,
            "{:.1f} [{:.1f}-{:.1f}] {:.0f}".format(
                b["mean"], b["lo"], b["hi"], b["med"]),
            "{:.1f} [{:.1f}-{:.1f}] {:.0f}".format(
                f["mean"], f["lo"], f["hi"], f["med"]),
            "{:.1f} / {:.1f} ({})".format(s["mean"], s["med"], s["n"])))

    for out, fn in ((args.tikz, lambda p: open(p, "w").write(
                        tikz(a, levels, dots, stats))),
                    (args.svg, lambda p: render_svg(
                        a, totals, levels, dots, stats, p))):
        if out:
            d = os.path.dirname(os.path.abspath(out))
            if d:
                os.makedirs(d, exist_ok=True)
            fn(out)
            print("wrote {}".format(out))


if __name__ == "__main__":
    main()
