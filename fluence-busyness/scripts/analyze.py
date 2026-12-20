#!/usr/bin/env python3
"""Paired analysis of the Fluence busy-ness sweep.

Reads the raw pod JSON that scripts/experiment.sh collected and reports,
per level, the PAIRED per-trial contrast (both arms replayed the same
sampled depth, so each trial yields one difference):

  held_pod_s     pod-seconds the gang occupied: the sum over pods of
                 (last container finish - first container start), from the
                 kubelet's own timestamps. The Kubernetes analog of
                 ../busyness/'s held core-seconds.
  saved_pod_s    baseline held - coscheduled held, per trial
  ungate_lat_s   coscheduled only: first worker running - the sidecar's
                 "task ready" line. The real latency Fluence's gating adds,
                 which the mock cannot fake.

Point estimates are medians with 95% bootstrap confidence intervals
(10,000 resamples, seeded); means beside them. A trial with any pod not
Succeeded, or with a missing arm, is censored: counted and reported,
never silently dropped.

    python3 scripts/analyze.py results > results/summary.txt
"""

import datetime
import glob
import json
import os
import random
import re
import statistics
import sys

LEVEL_ORDER = {"idle": 0, "today": 1, "x2": 2, "x5": 5, "x10": 10}


def ts(s):
    if not s:
        return None
    return datetime.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def pod_span(pod):
    """(first container start, last container finish, succeeded) or None."""
    starts, ends = [], []
    for c in pod.get("status", {}).get("containerStatuses", []) or []:
        term = (c.get("state") or {}).get("terminated") or {}
        if term:
            starts.append(ts(term.get("startedAt")))
            ends.append(ts(term.get("finishedAt")))
    starts = [s for s in starts if s]
    ends = [e for e in ends if e]
    if not starts or not ends:
        return None
    return min(starts), max(ends), pod["status"].get("phase") == "Succeeded"


def read_arm(path):
    """One raw JSON -> {held_pod_s, ok, worker_starts, n_pods}."""
    with open(path) as f:
        pods = json.load(f).get("items", [])
    held, ok, worker_starts = 0.0, True, []
    for pod in pods:
        span = pod_span(pod)
        if span is None:
            ok = False
            continue
        start, end, succeeded = span
        held += end - start
        ok = ok and succeeded
        if pod["metadata"]["labels"].get("fb-role") == "worker":
            worker_starts.append(start)
    return {
        "held": held,
        "ok": ok and bool(pods),
        "worker_starts": worker_starts,
        "n": len(pods),
    }


READY = re.compile(r"\[fluence\] (\S+) task ready")


def ready_ts(log_path):
    """The sidecar's own 'task ready' timestamp, or None."""
    try:
        with open(log_path) as f:
            for line in f:
                m = READY.search(line)
                if m:
                    return ts(m.group(1))
    except OSError:
        return None
    return None


def boot_ci(xs, stat=statistics.median, n=10000, seed=7):
    if len(xs) < 2:
        return (None, None)
    rng = random.Random(seed)
    reps = sorted(stat(rng.choices(xs, k=len(xs))) for _ in range(n))
    return (reps[int(0.025 * n)], reps[int(0.975 * n)])


def fmt(v):
    return "{:8.2f}".format(v) if v is not None else "       -"


def read_meta(outdir):
    """(level, trial) -> extra wait seconds the record carries beyond what
    was slept. experiment.sh executes the mock queue at meta's "service" and
    "overhead" and records the trial at "report_service" and
    "report_overhead" (the plan's drawn empty-queue cost): the difference is
    deterministic mock-queue time, charged to whoever sat through it, the
    whole gang for the baseline and the scout pod for coscheduling. Runs
    that predate meta.csv get no addition."""
    import csv

    extra = {}
    try:
        with open(os.path.join(outdir, "meta.csv")) as f:
            for row in csv.DictReader(f):
                s = float(row["service"])
                r = float(row.get("report_service") or row["service"])
                o = float(row["overhead"])
                ro = float(row.get("report_overhead") or row["overhead"])
                extra[(row["level"], int(row["trial"]))] = (
                    (r - s) * float(row["depth"]) + (ro - o),
                    int(row["size"]),
                )
    except OSError:
        pass
    return extra


def main(outdir):
    raw = os.path.join(outdir, "raw")
    extras = read_meta(outdir)
    trials = {}  # (level, trial) -> {arm: record}
    for path in sorted(glob.glob(os.path.join(raw, "*.json"))):
        name = os.path.basename(path)[: -len(".json")]
        level, t, arm = name.rsplit("-", 2)
        rec = read_arm(path)
        if arm == "coscheduled":
            rec["ready"] = ready_ts(
                os.path.join(outdir, "logs", name + "-sidecar.log")
            )
        trials.setdefault((level, int(t[1:])), {})[arm] = rec

    by_level = {}
    for (level, t), arms in sorted(trials.items()):
        by_level.setdefault(level, {"saved": [], "lat": [], "censored": 0, "n": 0})
        rec = by_level[level]
        rec["n"] += 1
        base, co = arms.get("baseline"), arms.get("coscheduled")
        if not base or not co or not base["ok"] or not co["ok"]:
            rec["censored"] += 1
            continue
        extra, size = extras.get((level, t), (0.0, 0))
        base_held = base["held"] + size * extra
        co_held = co["held"] + extra  # the scout pod sits through it
        rec["saved"].append(base_held - co_held)
        if co.get("ready") and co["worker_starts"]:
            rec["lat"].append(min(co["worker_starts"]) - co["ready"])

    print(
        "level      trials censored | saved_pod_s median [95% CI]          mean"
        " | ungate_lat_s median"
    )
    for level in sorted(by_level, key=lambda l: LEVEL_ORDER.get(l, 99)):
        rec = by_level[level]
        xs = rec["saved"]
        med = statistics.median(xs) if xs else None
        mean = statistics.fmean(xs) if xs else None
        lo, hi = boot_ci(xs) if xs else (None, None)
        lat = statistics.median(rec["lat"]) if rec["lat"] else None
        print(
            "{:<10} {:>6} {:>8} | {} [{} {}] {} | {}".format(
                level, rec["n"], rec["censored"], fmt(med), fmt(lo), fmt(hi),
                fmt(mean), fmt(lat),
            )
        )
    total_censored = sum(r["censored"] for r in by_level.values())
    if total_censored:
        print(
            "\n{} censored trial(s): a pod did not succeed or an arm is "
            "missing. The raw JSON says which.".format(total_censored)
        )


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "results")
