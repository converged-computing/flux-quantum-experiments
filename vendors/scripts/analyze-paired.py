#!/usr/bin/env python3
"""What paired.sh measured: core-seconds held, baseline against coscheduled.

    python3 scripts/analyze-paired.py results/paired/pairs.csv \\
        [results/paired/chain-gathered.jsonl]

The CSV holds raw eventlog timestamps, one row per arm per trial. Everything
reported here is derived from them:

    held        the classical allocation, (finish - alloc) * size. This is
                what the cluster paid. In the baseline it covers the vendor
                queue wait; in the coscheduled arm the job did not exist on
                any core until the scout released it, so it does not.
    scout       (scout_finish - scout_start) * 1, the price of coscheduling.
    total       held + scout, which is what the arms are compared on.
    wait        scout_start to the session memo: how long the vendor made us
                wait. Only the coscheduled arm can see this from outside.
    release     memo to the classical job's start: the hold's own overhead.

A censored row (timedout=1) is reported and excluded from the comparison
rather than dropped silently. With the default TRIALS=1 this is a paired
demonstration, not a sample: no confidence intervals are printed because
none would be honest.
"""

import json
import sys


def f(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def rows(path):
    with open(path) as fh:
        head = fh.readline().rstrip("\n").split(",")
        for line in fh:
            line = line.rstrip("\n")
            if line:
                yield dict(zip(head, line.split(",")))


def derive(r):
    """The per-row numbers, or None where an event is missing."""
    size = int(r["size"])
    alloc, finish = f(r["alloc"]), f(r["finish"])
    held = (finish - alloc) * size if None not in (alloc, finish) else None
    ss, sf = f(r["scout_start"]), f(r["scout_finish"])
    scout = (sf - ss) * 1 if None not in (ss, sf) else 0.0
    pri, start = f(r["priority"]), f(r["start"])
    return {
        "held": held,
        "scout": scout,
        "total": None if held is None else held + scout,
        "wait": (pri - ss) if None not in (pri, ss) else None,
        "release": (start - pri) if None not in (start, pri) else None,
        "censored": r["timedout"] == "1",
    }


def num(v, unit="", nd=1):
    return "-" if v is None else "{:.{nd}f}{}".format(v, unit, nd=nd)


def main(argv):
    if len(argv) < 2:
        sys.exit(__doc__)
    table = [(r, derive(r)) for r in rows(argv[1])]
    if not table:
        sys.exit("no rows in {}".format(argv[1]))

    r0 = table[0][0]
    print("{} on {}".format(r0["vendor"], r0["device"]))
    print("{} cores, {} step chain, {} shots, {} fillers\n".format(
        r0["size"], r0["steps"], r0["shots"], r0["fillers"]))

    print("{:<13}{:>6}{:>12}{:>10}{:>12}{:>11}{:>11}".format(
        "arm", "trial", "held core-s", "scout", "total", "wait", "release"))
    for r, d in table:
        print("{:<13}{:>6}{:>12}{:>10}{:>12}{:>11}{:>11}{}".format(
            r["arm"], r["trial"], num(d["held"]), num(d["scout"]),
            num(d["total"]), num(d["wait"], "s"),
            num(d["release"], "s", 4) if d["release"] is not None else "-",
            "  CENSORED" if d["censored"] else ""))

    # pair the arms trial by trial, since both arms of a trial saw the same
    # device within minutes of each other and nothing else is comparable
    by = {}
    for r, d in table:
        if not d["censored"] and d["total"] is not None:
            by.setdefault(r["trial"], {})[r["arm"]] = d
    pairs = [(t, v["baseline"], v["coscheduled"])
             for t, v in sorted(by.items())
             if "baseline" in v and "coscheduled" in v]
    if not pairs:
        print("\nno complete pair yet: need both arms of one trial uncensored")
        return 0
    print()
    for t, b, c in pairs:
        saved = b["total"] - c["total"]
        ratio = (b["total"] / c["total"]) if c["total"] else float("nan")
        print("trial {}: baseline {:.1f} core-s, coscheduled {:.1f} core-s, "
              "returned {:.1f} ({:.2f}x)".format(
                  t, b["total"], c["total"], saved, ratio))

    if len(argv) > 2:
        chain_stats(argv[2])
    return 0


def chain_stats(path):
    """The vendor's own side of it: where each task sat in the queue.

    This is the only place the normal/priority counts appear, and they are
    how you tell from outside whether the hold's token did anything.
    """
    try:
        records = [json.loads(ln) for ln in open(path) if ln.strip()]
    except (IOError, ValueError) as exc:
        print("\ncould not read {}: {}".format(path, exc))
        return
    if not records:
        return
    print("\nvendor side, per chain:")
    for r in records:
        before = r.get("device_before") or {}
        print("  arm={} device={} before: normal={} priority={} status={}".format(
            r.get("arm", "?"), (r.get("device") or "")[-24:],
            before.get("normal"), before.get("priority"), before.get("status")))
        for t in r.get("tasks", []):
            print("    in_hold={} queue={} pos {}->{} wait={} turnaround={} {}".format(
                t.get("in_hold"), t.get("queue"), t.get("position"),
                t.get("position_last"), num(f(t.get("wait_s")), "s"),
                num(f(t.get("turnaround_s")), "s"), t.get("status")))
        s = r.get("summary") or {}
        print("    steps={} acceptance={} steps/hour={}".format(
            s.get("steps"), s.get("acceptance"),
            num(f(s.get("steps_per_hour")), "", 2)))
        for note in r.get("notes") or []:
            print("    note: {}".format(note))


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
