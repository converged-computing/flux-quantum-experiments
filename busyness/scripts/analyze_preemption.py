#!/usr/bin/env python3
"""Summarize the backfill arm: reclaimed reservation time and release cost.

Reads results-preemption/<level>.csv (pair rows, written by preemption.sh)
and fillers-<level>.csv (one row per filler). For each trial:

  wait       release - submit, the vendor wait the pair sat out
  window     size x wait, the reserved core-seconds that would have idled
  reclaimed  sum over fillers of cores x (release - filler start), the part
             of the window preemptible work actually used
  fraction   reclaimed / window
  release    classical start - release, the cost of evicting the occupants
  to start   (settle period plus teardown; milliseconds when nothing runs
             on the space)

    python3 scripts/analyze_preemption.py results-preemption
"""

import csv
import glob
import os
import random
import statistics
import sys

ORDER = ["idle", "today", "x2", "x5", "x10"]

# Each row carries two service times: "service" is what the mock queue
# executed at, "report_service" is what the trial is recorded at. The
# difference in wait, (report_service - service) x depth, is deterministic
# time in the mock queue, added to the record instead of slept. The cores
# that sit through it are charged for it: the pair's reserved cores idle
# unless fillers were on them, in which case the fillers keep them covered.
# Everything scheduled, polled, preempted, or released was executed.


def boot_ci(xs, n=10000, seed=7):
    if len(xs) < 2:
        return (float("nan"), float("nan"))
    rng = random.Random(seed)
    means = sorted(
        statistics.fmean(rng.choices(xs, k=len(xs))) for _ in range(n)
    )
    return means[int(0.025 * n)], means[int(0.975 * n)]


def read_level(dirname, level):
    pairs = {}
    with open(os.path.join(dirname, f"{level}.csv")) as f:
        for row in csv.DictReader(f):
            if row["timedout"] == "1" or not row["priority"]:
                continue
            key = (row["depth"], row["trial"])
            service = float(row["service"])
            report = float(row.get("report_service") or row["service"])
            pairs[key] = {
                "size": int(row["size"]),
                "submit": float(row["submit"]),
                "release": float(row["priority"]),
                "start": float(row["start"]) if row["start"] else None,
                "extra": (report - service) * float(row["depth"]),
            }
    fillers = {}
    fpath = os.path.join(dirname, f"fillers-{level}.csv")
    if os.path.exists(fpath):
        with open(fpath) as f:
            for row in csv.DictReader(f):
                key = (row["depth"], row["trial"])
                fillers.setdefault(key, []).append(row)
    return pairs, fillers


def level_stats(pairs, fillers):
    waits, fracs, rts, reclaims, preempted = [], [], [], [], []
    for key, p in pairs.items():
        wait = p["release"] - p["submit"] + p["extra"]
        if wait <= 0:
            continue
        window = p["size"] * wait
        got = 0.0
        npre = 0
        covered = 0  # cores the fillers held when the release came
        for f in fillers.get(key, []):
            if f["start"]:
                got += int(f["cores"]) * max(0.0, p["release"] - float(f["start"]))
                covered += int(f["cores"])
            if f["preempt"]:
                npre += 1
        got += covered * p["extra"]
        waits.append(wait)
        reclaims.append(got)
        fracs.append(got / window)
        preempted.append(npre)
        if p["start"] is not None:
            rts.append(p["start"] - p["release"])
    return waits, reclaims, fracs, rts, preempted


def main():
    dirname = sys.argv[1] if len(sys.argv) > 1 else "results-preemption"
    levels = [
        l for l in ORDER if os.path.exists(os.path.join(dirname, f"{l}.csv"))
    ] or sorted(
        os.path.basename(p)[: -len(".csv")]
        for p in glob.glob(os.path.join(dirname, "*.csv"))
        if not os.path.basename(p).startswith(("fillers-", "summary"))
    )
    all_fracs, all_rts = [], []
    print(f"{'level':8} {'n':>3} {'wait_s':>8} {'reclaim_cs':>11} "
          f"{'fraction':>20} {'release_to_start_s':>20} {'preempted':>9}")
    for level in levels:
        pairs, fillers = read_level(dirname, level)
        waits, reclaims, fracs, rts, npre = level_stats(pairs, fillers)
        if not waits:
            print(f"{level:8} {0:>3}")
            continue
        flo, fhi = boot_ci(fracs)
        rlo, rhi = boot_ci(rts)
        print(
            f"{level:8} {len(waits):>3} {statistics.fmean(waits):>8.1f} "
            f"{statistics.fmean(reclaims):>11.1f} "
            f"{statistics.fmean(fracs):>6.3f} [{flo:.3f}, {fhi:.3f}] "
            f"{statistics.fmean(rts):>7.2f} [{rlo:.2f}, {rhi:.2f}] "
            f"{statistics.fmean(npre):>9.1f}"
        )
        all_fracs += fracs
        all_rts += rts
    if all_fracs:
        print(
            f"\noverall  mean fraction reclaimed "
            f"{statistics.fmean(all_fracs):.3f}  "
            f"median release-to-start {statistics.median(all_rts):.2f}s  "
            f"max {max(all_rts):.2f}s  n={len(all_fracs)}"
        )


if __name__ == "__main__":
    main()
