#!/usr/bin/env python3
"""The Kubernetes figures: what gang placement costs when it is not atomic.

    ./fig-fluence.py --braket ../../quantum-braket \\
        --tikz out/fluence.tex --svg out/fluence.svg

Reads, and never writes, two experiments in the quantum-braket repository:

  (a) experiments/4-group/results/contention.csv
      18 gangs per scheduler (3 applications x sizes 1, 2, 4, x2 reps) run
      under contention. Panel (a) plots mean worker idle node-seconds per
      gang against gang size, which is the quantity the cluster pays when a
      gang is placed a pod at a time.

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
ARMS = [("default", "default-scheduler", DEFAULT_C),
        ("fluence", "Fluence", FLUENCE_C)]
SIZES_A = [1, 2, 4]
SIZES_B = [3, 5, 9]


def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def panel_a(root):
    """Mean worker idle node-seconds per gang, by gang size and scheduler."""
    path = os.path.join(root, "experiments", "4-group", "results",
                        "contention.csv")
    rows = list(csv.DictReader(open(path)))
    out, totals = {}, {}
    for arm, _label, _c in ARMS:
        mine = [r for r in rows if r["scheduler"] == arm]
        totals[arm] = sum(num(r["worker_idle_node_s"]) or 0 for r in mine)
        out[arm] = []
        for size in SIZES_A:
            vals = [num(r["worker_idle_node_s"]) for r in mine
                    if int(r["size"]) == size]
            vals = [v for v in vals if v is not None]
            out[arm].append(statistics.mean(vals) if vals else 0.0)
    return out, totals, len(rows)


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
    worst = max(runs, key=lambda r: num(r["mean_consumer_idle_s"]))
    return series, backends, {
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
def render_svg(a, totals, b, backends, worst, path, width=600):
    height = 230
    c = svg.Canvas(width, height)
    pw, ph = 218, 132
    ax, ay = 54, 58
    bx, by = 356, 58

    def axes(x, y, top, xs, xlabel, ylabel, title):
        c.text(x - 36, y - 24, title, size=11, weight="bold")
        c.text(x - 36, y - 11, ylabel, size=9, color="#555")
        for i in range(5):
            gy = y + ph - i * ph / 4.0
            c.line(x, gy, x + pw, gy, color="#ececec", width=1)
            c.text(x - 6, gy + 3, "{:g}".format(top * i / 4.0), size=8,
                   anchor="end", color="#555")
        c.line(x, y + ph, x + pw, y + ph, color="#888", width=1)
        c.line(x, y, x, y + ph, color="#888", width=1)
        for i, s in enumerate(xs):
            px = x + (i + 0.5) * pw / len(xs)
            c.text(px, y + ph + 13, str(s), size=9, anchor="middle")
        c.text(x + pw / 2, y + ph + 27, xlabel, size=9, anchor="middle",
               color="#555")

    # (a) grouped bars
    top_a = nice_top(max(max(v) for v in a.values()))
    axes(ax, ay, top_a, SIZES_A, "gang size (nodes)",
         "worker idle, node-seconds", "(a) gang placement under contention")
    slot = pw / float(len(SIZES_A))
    bw = slot * 0.3
    for j, (arm, label, col) in enumerate(ARMS):
        for i, v in enumerate(a[arm]):
            h = v / top_a * ph
            px = ax + i * slot + slot / 2 + (j - 1) * bw - bw / 2 + bw / 2
            c.rect(px, ay + ph - h, bw, h, col,
                   title="{} size {}: {:.1f} node-s".format(label, SIZES_A[i], v))
            if v > 0:
                c.text(px + bw / 2, ay + ph - h - 3, "{:.0f}".format(v),
                       size=8, anchor="middle", color="#333")
    c.text(ax + 4, ay + 12, "total over 18 gangs: {:.0f} vs {:.0f} node-s"
           .format(totals["default"], totals["fluence"]), size=8, color="#555")

    # (b) lines, one faint per backend, bold median across backends
    allv = [v for arm in b for s in b[arm].values() for v in s]
    top_b = nice_top(max(allv))
    axes(bx, by, top_b, SIZES_B, "gang size (pods)",
         "idle per consumer, seconds", "(b) across five backends")

    def px(i):
        return bx + (i + 0.5) * pw / len(SIZES_B)

    def py(v):
        return by + ph - v / top_b * ph

    for arm, label, col in ARMS:
        for name, vals in b[arm].items():
            c.polyline([(px(i), py(v)) for i, v in enumerate(vals)],
                       col, width=0.9, opacity=0.33)
        med = [statistics.median([b[arm][n][i] for n in backends])
               for i in range(len(SIZES_B))]
        c.polyline([(px(i), py(v)) for i, v in enumerate(med)], col, width=2.2)
        for i, v in enumerate(med):
            c.circle(px(i), py(v), 3, col)
        c.text(px(len(SIZES_B) - 1) + 6, py(med[-1]) + 3, label, size=8,
               color=col)
    dmed = [statistics.median([b["default"][n][i] for n in backends])
            for i in range(len(SIZES_B))]
    fmed = [statistics.median([b["fluence"][n][i] for n in backends])
            for i in range(len(SIZES_B))]
    for i in range(len(SIZES_B)):
        c.text(px(i), by - 4, "{:.1f}x".format(dmed[i] / fmed[i]), size=8,
               anchor="middle", color="#333")
    return c.save(path)


# --------------------------------------------------------------- TikZ ----
def tikz(a, totals, b, backends, worst):
    PW, PH = 3.55, 2.45          # one panel's plot area, cm
    GAP = 1.05
    L = []
    add = L.append
    add("% generated by figures/fig-fluence.py, do not edit")
    add("\\resizebox{\\columnwidth}{!}{%")
    add("\\begin{tikzpicture}[x=1cm,y=1cm]")
    add("\\useasboundingbox (-0.95,0.72) rectangle (%.2f,-%.2f);"
        % (PW * 2 + GAP + 0.30, PH + 0.80))
    add("\\scriptsize")
    add("\\definecolor{armdef}{HTML}{255DE0}")
    add("\\definecolor{armflu}{HTML}{F47230}")
    col = {"default": "armdef", "fluence": "armflu"}

    def axes(x0, top, xs, xlabel, ylabel, title):
        add("\\node[anchor=west,inner sep=0pt] at (%.2f,0.55) "
            "{\\scriptsize\\bfseries %s};" % (x0 - 0.80, title))
        add("\\node[anchor=west,inner sep=0pt] at (%.2f,0.27) "
            "{\\tiny %s};" % (x0 - 0.80, ylabel))
        for i in range(5):
            gy = -PH + i * PH / 4.0
            add("\\draw[gray!18,line width=0.2pt] (%.2f,%.3f) -- ++(%.2f,0);"
                % (x0, gy, PW))
            add("\\node[anchor=east,inner sep=1pt] at (%.2f,%.3f) {\\tiny %g};"
                % (x0 - 0.05, gy, top * i / 4.0))
        add("\\draw[gray!60,line width=0.3pt] (%.2f,-%.2f) -- ++(%.2f,0);"
            % (x0, PH, PW))
        add("\\draw[gray!60,line width=0.3pt] (%.2f,-%.2f) -- ++(0,%.2f);"
            % (x0, PH, PH))
        for i, s in enumerate(xs):
            cx = x0 + (i + 0.5) * PW / len(xs)
            add("\\node[anchor=north,inner sep=2pt] at (%.2f,-%.2f) "
                "{\\tiny %s};" % (cx, PH, s))
        add("\\node[anchor=north,inner sep=1pt] at (%.2f,-%.2f) {\\tiny %s};"
            % (x0 + PW / 2, PH + 0.26, xlabel))

    # (a)
    top_a = nice_top(max(max(v) for v in a.values()))
    axes(0.0, top_a, SIZES_A, "gang size (nodes)",
         "worker idle, node-seconds", "(a) gang placement under contention")
    slot = PW / float(len(SIZES_A))
    bw = slot * 0.3
    for j, (arm, _label, _c) in enumerate(ARMS):
        for i, v in enumerate(a[arm]):
            h = v / top_a * PH
            x = i * slot + slot / 2 + (j - 1) * bw
            add("\\fill[%s] (%.3f,-%.3f) rectangle ++(%.3f,%.3f);"
                % (col[arm], x, PH, bw, h))
            if v > 0:
                add("\\node[anchor=south,inner sep=1pt] at (%.3f,%.3f) "
                    "{\\tiny %.0f};" % (x + bw / 2, -PH + h, v))
    add("\\node[anchor=north west,inner sep=1pt,text=gray!70] at "
        "(%.2f,%.2f) {\\tiny total over 18 gangs: %.0f vs %.0f node-s};"
        % (0.06, -0.06, totals["default"], totals["fluence"]))

    # (b)
    x0 = PW + GAP
    allv = [v for arm in b for s in b[arm].values() for v in s]
    top_b = nice_top(max(allv))
    axes(x0, top_b, SIZES_B, "gang size (pods)",
         "idle per consumer, seconds", "(b) across five backends")

    def pt(i, v):
        return (x0 + (i + 0.5) * PW / len(SIZES_B), -PH + v / top_b * PH)

    for arm, label, _c in ARMS:
        for name, vals in b[arm].items():
            pts = " -- ".join("(%.3f,%.3f)" % pt(i, v)
                              for i, v in enumerate(vals))
            add("\\draw[%s,opacity=0.33,line width=0.25pt] %s;"
                % (col[arm], pts))
        med = [statistics.median([b[arm][n][i] for n in backends])
               for i in range(len(SIZES_B))]
        pts = " -- ".join("(%.3f,%.3f)" % pt(i, v) for i, v in enumerate(med))
        add("\\draw[%s,line width=0.8pt] %s;" % (col[arm], pts))
        for i, v in enumerate(med):
            p = pt(i, v)
            add("\\fill[%s] (%.3f,%.3f) circle (0.045);" % (col[arm], p[0], p[1]))
        last = pt(len(SIZES_B) - 1, med[-1])
        add("\\node[anchor=west,inner sep=2pt,text=%s] at (%.3f,%.3f) "
            "{\\tiny %s};" % (col[arm], last[0], last[1], label))
    dmed = [statistics.median([b["default"][n][i] for n in backends])
            for i in range(len(SIZES_B))]
    fmed = [statistics.median([b["fluence"][n][i] for n in backends])
            for i in range(len(SIZES_B))]
    for i in range(len(SIZES_B)):
        add("\\node[anchor=south,inner sep=1pt] at (%.3f,%.2f) "
            "{\\tiny %.1f$\\times$};"
            % (x0 + (i + 0.5) * PW / len(SIZES_B), 0.02, dmed[i] / fmed[i]))
    add("\\end{tikzpicture}}")
    return "\n".join(L) + "\n"


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--braket", default="../../quantum-braket",
                    help="path to the quantum-braket repository (read only)")
    ap.add_argument("--tikz")
    ap.add_argument("--svg")
    args = ap.parse_args()

    root = os.path.abspath(args.braket)
    a, totals, n_a = panel_a(root)
    b, backends, worst, n_b = panel_b(root)

    print("(a) {} gang records from 4-group/results/contention.csv".format(n_a))
    print("{:<10}{:>8}{:>14}{:>14}".format("size", "n", "default", "Fluence"))
    for i, s in enumerate(SIZES_A):
        print("{:<10}{:>8}{:>14.1f}{:>14.1f}".format(
            s, 12, a["default"][i], a["fluence"][i]))
    print("{:<10}{:>8}{:>14.0f}{:>14.0f}   node-seconds in total".format(
        "all", n_a, totals["default"], totals["fluence"]))

    print("\n(b) {} runs from 2-gang/results, {} backends: {}".format(
        n_b, len(backends), ", ".join(backends)))
    print("{:<10}{:>14}{:>14}{:>10}".format(
        "pods", "default", "Fluence", "ratio"))
    for i, s in enumerate(SIZES_B):
        d = statistics.median([b["default"][n][i] for n in backends])
        f = statistics.median([b["fluence"][n][i] for n in backends])
        print("{:<10}{:>14.2f}{:>14.2f}{:>9.2f}x".format(s, d, f, d / f))
    print("\nlargest single run: {} n={} idled {:.0f} s per consumer "
          "behind a {:.0f} s device queue".format(
              worst["backend"], worst["pods"], worst["idle"], worst["qwait"]))

    for out, fn in ((args.tikz, lambda p: open(p, "w").write(
                        tikz(a, totals, b, backends, worst))),
                    (args.svg, lambda p: render_svg(
                        a, totals, b, backends, worst, p))):
        if out:
            d = os.path.dirname(os.path.abspath(out))
            if d:
                os.makedirs(d, exist_ok=True)
            fn(out)
            print("wrote {}".format(out))


if __name__ == "__main__":
    main()
