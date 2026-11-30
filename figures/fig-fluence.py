#!/usr/bin/env python3
"""The Kubernetes figures: what gang placement costs when it is not atomic.

    ./fig-fluence.py --braket ../../quantum-braket \\
        --wide --tikz out/fluence.tex --svg out/fluence.svg

Reads, and never writes, two experiments in the quantum-braket repository:

  (a) experiments/4-group/results/contention.csv
      18 gangs per scheduler (3 applications x sizes 1, 2, 4, x2 reps) run
      under contention. Panel (a) plots median worker idle node-seconds per
      gang against gang size, which is the quantity the cluster pays when a
      gang is placed a pod at a time. The median, not the mean: at size 2
      one default gang of six idled 93 node-seconds and the other five
      idled 0 or 1, so the mean reports a separation that is one gang.

  (b) experiments/2-gang/results/combined-<backend>-<arm>-n<pods>-*.csv
      5 backends x 2 schedulers x 3 gang sizes x 5 repeats. Panel (b) plots
      the median per-consumer idle seconds against gang size, one faint line
      per backend and the across-backend median in bold.

Panel (b) is the one worth having. Plotting total idle against gang size
only shows that more workers idle for longer, which is arithmetic. Per
consumer, the default scheduler is flat and Fluence rises, so Fluence's
advantage narrows as gangs grow: that is a real limitation and it is
invisible in the total.

One run is excluded from no statistic and dominates any mean it enters: an
iqm_emerald gang of 3 under the default scheduler whose consumers idled
9,580 s because the real device had a 9,575 s queue. Medians are used
throughout so it neither distorts nor disappears; the caption should report
it, because it is the paper's own argument happening by accident.
"""

import argparse
import csv
import glob
import os
import re
import statistics
import sys

sys.path.insert(0, os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "queues", "scripts"))
import svg  # noqa: E402

# the paper's arm colours: baseline/default blue, the held arm orange
DEFAULT_C = "#255DE0"
FLUENCE_C = "#F47230"
ARMS = [("default", "default", DEFAULT_C),
        ("fluence", "Fluence", FLUENCE_C)]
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
SIZES_B = [3, 5, 9]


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
    out, totals, by_size, makespan = {}, {}, {}, {}
    for arm, _label, _c in ARMS:
        mine = [r for r in rows if r["scheduler"] == arm]
        totals[arm] = sum(num(r["worker_idle_node_s"]) or 0 for r in mine)
        # The workload-level result, and the only end-to-end one that holds:
        # per gang, creation to completion spans 40-385s against 38-356s at
        # size 4, six gangs a cell, so the medians say nothing. The makespan
        # is one number per arm with no distribution to overlap.
        makespan[arm] = max(num(r["done_after_s"]) or 0 for r in mine)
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
    return out, totals, by_size, makespan, len(rows)


def panel_b(root):
    """Median per-consumer idle seconds, by gang size, scheduler, backend."""
    pattern = os.path.join(root, "experiments", "2-gang", "results",
                           "combined-*-n[0-9]*.csv")
    runs = []
    for path in glob.glob(pattern):
        for r in csv.DictReader(open(path)):
            if r.get("scheduler") and num(r.get("mean_consumer_idle_s")):
                runs.append(r)
    per = {}
    for r in runs:
        key = (r["backend"], r["scheduler"], int(r["n_pods"]))
        per.setdefault(key, []).append(num(r["mean_consumer_idle_s"]))
    backends = sorted({b for b, a, n in per
                       if all((b, arm, s) in per
                              for arm, _l, _c in ARMS for s in SIZES_B)})
    series = {}
    for arm, _label, _c in ARMS:
        series[arm] = {b: [statistics.median(per[(b, arm, s)])
                           for s in SIZES_B] for b in backends}
    pooled = {}
    for arm, _label, _c in ARMS:
        pooled[arm] = []
        for i, size in enumerate(SIZES_B):
            vals = sorted(v for b in backends for v in per[(b, arm, size)])
            # quartiles by the same nearest-rank rule used elsewhere here
            def q(p):
                k = min(len(vals) - 1, max(0, int(round(p * (len(vals) - 1)))))
                return vals[k]
            pooled[arm].append({"med": statistics.median(vals),
                                "lo": q(0.25), "hi": q(0.75), "n": len(vals)})
    worst = max(runs, key=lambda r: num(r["mean_consumer_idle_s"]))
    return series, backends, pooled, {
        "backend": worst["backend"],
        "pods": int(worst["n_pods"]),
        "idle": num(worst["mean_consumer_idle_s"]),
        "qwait": num(worst.get("qpu_queue_wait_s")),
    }, len(runs)


def nice_top(v):
    """A round axis maximum at or above v."""
    for step in (1, 2, 5, 10, 20, 25, 50, 100, 150, 200, 250, 500):
        if v <= step:
            return float(step)
    return float(int(v / 100 + 1) * 100)


# ---------------------------------------------------------------- SVG ----
def render_svg(a, totals, makespan, b, backends, pooled, worst, path,
               width=690):
    height = 230
    c = svg.Canvas(width, height)
    pw, nw, ph = 196, 52, 132
    ax, ay = 54, 58
    mx0 = ax + pw + 62
    bx, by = mx0 + nw + 74, 58

    def axes(x, y, top, xs, xlabel, ylabel, title, w=None):
        w = pw if w is None else w
        c.text(x - 36, y - 24, title, size=11, weight="bold")
        c.text(x - 36, y - 11, ylabel, size=9, color="#555")
        for i in range(5):
            gy = y + ph - i * ph / 4.0
            c.line(x, gy, x + w, gy, color="#ececec", width=1)
            c.text(x - 6, gy + 3, "{:g}".format(top * i / 4.0), size=8,
                   anchor="end", color="#555")
        c.line(x, y + ph, x + w, y + ph, color="#888", width=1)
        c.line(x, y, x, y + ph, color="#888", width=1)
        for i, s in enumerate(xs):
            px = x + (i + 0.5) * w / len(xs)
            c.text(px, y + ph + 13, str(s), size=9, anchor="middle")
        if xlabel:
            c.text(x + w / 2, y + ph + 27, xlabel, size=9, anchor="middle",
                   color="#555")

    # (a) grouped bars
    xs_a, a = drawn_a(a)
    top_a = nice_top(max(d["hi"] for v in a.values() for d in v))
    axes(ax, ay, top_a, xs_a, "gang size (nodes)",
         "worker idle per gang, node-seconds",
         "(a)")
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
    # (b) the workload, two bars: one number per arm, no distribution
    top_m = nice_top(max(makespan.values()))
    axes(mx0, ay, top_m, [], "", "workload makespan, seconds", "(b)", w=nw)
    for j, (arm, label, colr) in enumerate(ARMS):
        v = makespan[arm]
        h = v / top_m * ph
        bwm = nw / 2.0 * 0.56
        pxm = mx0 + (j + 0.5) * nw / 2.0 - bwm / 2
        c.rect(pxm, ay + ph - h, bwm, h, colr,
               title="{}: makespan {:.0f} s".format(label, v))
        c.text(pxm + bwm / 2, ay + ph - h - 4, "{:.0f}".format(v), size=8,
               anchor="middle", color="#333")

    # (c) lines, one faint per backend, bold median across backends
    allv = [v for arm in b for s in b[arm].values() for v in s]
    allv += [d["hi"] for arm in pooled for d in pooled[arm]]
    top_b = nice_top(max(allv))
    axes(bx, by, top_b, SIZES_B, "gang size (pods)",
         "idle per consumer, seconds", "(c)")

    def px(i):
        return bx + (i + 0.5) * pw / len(SIZES_B)

    def py(v):
        return by + ph - v / top_b * ph

    for arm, label, col in ARMS:
        for name, vals in b[arm].items():
            c.polyline([(px(i), py(v)) for i, v in enumerate(vals)],
                       col, width=0.9, opacity=0.33)
        med = [d["med"] for d in pooled[arm]]
        for i, d in enumerate(pooled[arm]):
            if d["hi"] > d["lo"]:
                c.line(px(i), py(d["hi"]), px(i), py(d["lo"]),
                       color=col, width=1.2)
                for yy in (d["hi"], d["lo"]):
                    c.line(px(i) - 2.5, py(yy), px(i) + 2.5, py(yy),
                           color=col, width=1.2)
        c.polyline([(px(i), py(v)) for i, v in enumerate(med)], col, width=2.2)
        for i, v in enumerate(med):
            c.circle(px(i), py(v), 3, col)
        c.text(px(len(SIZES_B) - 1) + 6, py(med[-1]) + 3, label, size=8,
               color=col)
    return c.save(path)


# --------------------------------------------------------------- TikZ ----
# \tiny ttfamily is about this wide per character at the drawing scale. Used
# only to reserve room for the series labels in the bounding box, which
# \resizebox then fits to the target width: a bad estimate cannot overflow.
CHAR_W = 0.106


def tikz(a, totals, makespan, b, backends, pooled, worst, wide=False):
    # narrow: one IEEE column. wide: a figure* across both, where the same
    # drawing is scaled up rather than down, so \tiny lands near 7pt instead
    # of under 5pt and the panels are actually readable.
    if wide:
        PW, PH, GAP, NW, target = 4.60, 2.70, 1.35, 1.15, "\\textwidth"
    else:
        PW, PH, GAP, NW, target = 3.55, 2.45, 1.05, 0.95, "\\columnwidth"
    L = []
    add = L.append
    add("% generated by figures/fig-fluence.py, do not edit")
    # the rightmost thing drawn is the series label hanging off panel (b)
    xb = PW + GAP + NW + GAP
    right = max(xb + PW + 0.30,
                xb + (len(SIZES_B) - 0.5) * PW / len(SIZES_B) + 0.08
                + max(len(lbl) for _a, lbl, _c in ARMS) * CHAR_W)
    add("\\resizebox{%s}{!}{%%" % target)
    add("\\begin{tikzpicture}[x=1cm,y=1cm]")
    add("\\useasboundingbox (-0.95,0.72) rectangle (%.2f,-%.2f);"
        % (right, PH + 0.80))
    add("\\scriptsize")
    add("\\definecolor{armdef}{HTML}{255DE0}")
    add("\\definecolor{armflu}{HTML}{F47230}")
    col = {"default": "armdef", "fluence": "armflu"}

    def axes(x0, top, xs, xlabel, ylabel, title, w=None):
        w = PW if w is None else w
        add("\\node[anchor=west,inner sep=0pt] at (%.2f,0.55) "
            "{\\scriptsize\\bfseries %s};" % (x0 - 0.80, title))
        add("\\node[anchor=west,inner sep=0pt] at (%.2f,0.27) "
            "{\\tiny %s};" % (x0 - 0.80, ylabel))
        for i in range(5):
            gy = -PH + i * PH / 4.0
            add("\\draw[gray!18,line width=0.2pt] (%.2f,%.3f) -- ++(%.2f,0);"
                % (x0, gy, w))
            add("\\node[anchor=east,inner sep=1pt] at (%.2f,%.3f) {\\tiny %g};"
                % (x0 - 0.05, gy, top * i / 4.0))
        add("\\draw[gray!60,line width=0.3pt] (%.2f,-%.2f) -- ++(%.2f,0);"
            % (x0, PH, w))
        add("\\draw[gray!60,line width=0.3pt] (%.2f,-%.2f) -- ++(0,%.2f);"
            % (x0, PH, PH))
        for i, s in enumerate(xs):
            cx = x0 + (i + 0.5) * w / len(xs)
            add("\\node[anchor=north,inner sep=2pt] at (%.2f,-%.2f) "
                "{\\tiny %s};" % (cx, PH, s))
        if xlabel:
            add("\\node[anchor=north,inner sep=1pt] at (%.2f,-%.2f) "
                "{\\tiny %s};" % (x0 + w / 2, PH + 0.26, xlabel))

    # (a)
    xs_a, a = drawn_a(a)
    top_a = nice_top(max(d["hi"] for v in a.values() for d in v))
    axes(0.0, top_a, xs_a, "gang size (nodes)",
         "worker idle per gang, node-seconds",
         "(a)")
    slot = PW / float(len(xs_a))
    bw = slot * 0.3
    for j, (arm, _label, _c) in enumerate(ARMS):
        for i, d in enumerate(a[arm]):
            v = d["med"]
            h = v / top_a * PH
            x = i * slot + slot / 2 + (j - 1) * bw
            add("\\fill[%s] (%.3f,-%.3f) rectangle ++(%.3f,%.3f);"
                % (col[arm], x, PH, bw, h))
            mx = x + bw / 2
            if d["hi"] > d["lo"]:
                ylo, yhi = -PH + d["lo"] / top_a * PH, -PH + d["hi"] / top_a * PH
                add("\\draw[gray!85,line width=0.3pt] (%.3f,%.3f) -- (%.3f,%.3f);"
                    % (mx, ylo, mx, yhi))
                for yy in (ylo, yhi):
                    add("\\draw[gray!85,line width=0.3pt] (%.3f,%.3f) -- ++(0.07,0);"
                        % (mx - 0.035, yy))
            if v > 0:
                top = -PH + max(h, d["hi"] / top_a * PH)
                add("\\node[anchor=south,inner sep=1pt] at (%.3f,%.3f) "
                    "{\\tiny %.0f};" % (mx, top, v))
    # (b) the workload, two bars
    xm = PW + GAP
    top_m = nice_top(max(makespan.values()))
    axes(xm, top_m, [], "", "workload makespan, seconds", "(b)", w=NW)
    for j, (arm, _label, _c) in enumerate(ARMS):
        v = makespan[arm]
        h = v / top_m * PH
        bwm = NW / 2.0 * 0.56
        x = xm + (j + 0.5) * NW / 2.0 - bwm / 2
        add("\\fill[%s] (%.3f,-%.3f) rectangle ++(%.3f,%.3f);"
            % (col[arm], x, PH, bwm, h))
        add("\\node[anchor=south,inner sep=1pt] at (%.3f,%.3f) "
            "{\\tiny %.0f};" % (x + bwm / 2, -PH + h, v))

    # (c)
    x0 = xm + NW + GAP
    allv = [v for arm in b for s in b[arm].values() for v in s]
    allv += [d["hi"] for arm in pooled for d in pooled[arm]]
    top_b = nice_top(max(allv))
    axes(x0, top_b, SIZES_B, "gang size (pods)",
         "idle per consumer, seconds", "(c)")

    def pt(i, v):
        return (x0 + (i + 0.5) * PW / len(SIZES_B), -PH + v / top_b * PH)

    for arm, label, _c in ARMS:
        for name, vals in b[arm].items():
            pts = " -- ".join("(%.3f,%.3f)" % pt(i, v)
                              for i, v in enumerate(vals))
            add("\\draw[%s,opacity=0.33,line width=0.25pt] %s;"
                % (col[arm], pts))
        med = [d["med"] for d in pooled[arm]]
        for i, d in enumerate(pooled[arm]):
            if d["hi"] > d["lo"]:
                xl, ylo = pt(i, d["lo"])
                _x, yhi = pt(i, d["hi"])
                add("\\draw[%s,line width=0.3pt] (%.3f,%.3f) -- (%.3f,%.3f);"
                    % (col[arm], xl, ylo, xl, yhi))
                for yy in (ylo, yhi):
                    add("\\draw[%s,line width=0.3pt] (%.3f,%.3f) -- ++(0.07,0);"
                        % (col[arm], xl - 0.035, yy))
        pts = " -- ".join("(%.3f,%.3f)" % pt(i, v) for i, v in enumerate(med))
        add("\\draw[%s,line width=0.8pt] %s;" % (col[arm], pts))
        for i, v in enumerate(med):
            p = pt(i, v)
            add("\\fill[%s] (%.3f,%.3f) circle (0.045);" % (col[arm], p[0], p[1]))
        last = pt(len(SIZES_B) - 1, med[-1])
        add("\\node[anchor=west,inner sep=2pt,text=%s] at (%.3f,%.3f) "
            "{\\tiny %s};" % (col[arm], last[0], last[1], label))
    add("\\end{tikzpicture}}")
    return "\n".join(L) + "\n"


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--braket", default="../../quantum-braket",
                    help="path to the quantum-braket repository (read only)")
    ap.add_argument("--tikz")
    ap.add_argument("--svg")
    ap.add_argument("--wide", action="store_true",
                    help="size the TikZ for a figure* across both columns")
    args = ap.parse_args()

    root = os.path.abspath(args.braket)
    a, totals, by_size, makespan, n_a = panel_a(root)
    b, backends, pooled, worst, n_b = panel_b(root)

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

    print("\n(b) {} runs from 2-gang/results, {} backends: {}".format(
        n_b, len(backends), ", ".join(backends)))
    print("{:<8}{:>5}{:>22}{:>22}{:>9}".format(
        "pods", "n", "default med [IQR]", "Fluence med [IQR]", "ratio"))
    for i, size in enumerate(SIZES_B):
        d, f = pooled["default"][i], pooled["fluence"][i]
        print("{:<8}{:>5}{:>22}{:>22}{:>8.2f}x".format(
            size, d["n"],
            "{:.2f} [{:.1f}-{:.1f}]".format(d["med"], d["lo"], d["hi"]),
            "{:.2f} [{:.1f}-{:.1f}]".format(f["med"], f["lo"], f["hi"]),
            d["med"] / f["med"]))
    print("\nlargest single run: {} n={} idled {:.0f} s per consumer "
          "behind a {:.0f} s device queue".format(
              worst["backend"], worst["pods"], worst["idle"], worst["qwait"]))

    for out, fn in ((args.tikz, lambda p: open(p, "w").write(
                        tikz(a, totals, makespan, b, backends, pooled,
                             worst, wide=args.wide))),
                    (args.svg, lambda p: render_svg(
                        a, totals, makespan, b, backends, pooled,
                        worst, p))):
        if out:
            d = os.path.dirname(os.path.abspath(out))
            if d:
                os.makedirs(d, exist_ok=True)
            fn(out)
            print("wrote {}".format(out))


if __name__ == "__main__":
    main()
