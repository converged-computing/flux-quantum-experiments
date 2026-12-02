#!/usr/bin/env python3
"""Build a versioned release bundle of the queue dataset.

Streams the raw sample files once and writes, under --out:

    braket.csv.gz / ibm.csv.gz / ionq.csv.gz   one row per sample, the
                                               vendor's own fields
    errors.csv.gz                              the failed calls, kept
    raw/<source>.jsonl.gz                      every raw line, verbatim
    distribution.json, analysis.txt,           the distilled views, frozen
    changes.json                               as released
    MANIFEST.json                              window, per-device counts,
                                               sha256 of every file

The compact CSVs are what a reader loads; the raw files keep the full
vendor responses for provenance. Nothing is modified in place and the
bundle is self-describing, so a Zenodo version is exactly one bundle.

    python3 scripts/release.py results-days/queues.jsonl \\
        results/queues.jsonl results/queues --out release/v1

Pass --end 2026-11-26T00:00:00+00:00 to cut a window short; by default
everything in the sources is included.
"""

import argparse
import csv
import glob
import gzip
import hashlib
import io
import json
import os
import subprocess
import sys

FIELDS = {
    "braket": ["ts", "device", "status", "open", "normal", "priority", "jobs"],
    "ibm": ["ts", "device", "status_msg", "operational", "pending_jobs",
            "qubits"],
    "ionq": ["ts", "device", "status", "degraded", "has_access",
             "average_queue_time", "last_updated"],
}
ERROR_FIELDS = ["ts", "vendor", "device", "error"]


def sources(paths):
    for p in paths:
        if os.path.isdir(p):
            yield from sorted(glob.glob(os.path.join(p, "*.jsonl")))
        else:
            yield p


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("sources", nargs="+",
                    help="raw .jsonl files or directories of them")
    ap.add_argument("--out", required=True, help="bundle directory to create")
    ap.add_argument("--end", default=None,
                    help="exclusive ISO cutoff on ts; default: everything")
    ap.add_argument("--distilled", default="results",
                    help="directory holding distribution.json, analysis.txt, "
                         "changes.json to freeze into the bundle")
    args = ap.parse_args()

    os.makedirs(os.path.join(args.out, "raw"), exist_ok=True)
    writers, handles = {}, {}
    for vendor, cols in list(FIELDS.items()) + [("errors", ERROR_FIELDS)]:
        path = os.path.join(args.out, "{}.csv.gz".format(vendor))
        handles[vendor] = io.TextIOWrapper(
            gzip.open(path, "wb", compresslevel=6), newline="")
        writers[vendor] = csv.writer(handles[vendor])
        writers[vendor].writerow(cols)

    counts = {}   # (vendor, device) -> n
    errors = 0
    lo = hi = None
    for src in sources(args.sources):
        name = os.path.basename(src)
        rawgz = os.path.join(args.out, "raw",
                             name + (".gz" if not name.endswith(".gz") else ""))
        print("reading", src, flush=True)
        with open(src) as f, gzip.open(rawgz, "wt", compresslevel=6) as rg:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    r = json.loads(line)
                except ValueError:
                    continue  # the half-written last line a power cut leaves
                ts = r.get("ts")
                if ts is None or (args.end and ts >= args.end):
                    continue
                rg.write(line + "\n")
                lo = ts if lo is None or ts < lo else lo
                hi = ts if hi is None or ts > hi else hi
                vendor = r.get("vendor")
                if "error" in r:
                    writers["errors"].writerow(
                        [ts, vendor, r.get("device"), r.get("error")])
                    errors += 1
                    continue
                if vendor not in FIELDS:
                    continue
                writers[vendor].writerow(
                    [r.get(c) for c in FIELDS[vendor]])
                counts[(vendor, r.get("device"))] = counts.get(
                    (vendor, r.get("device")), 0) + 1

    for h in handles.values():
        h.close()
    for name in ("distribution.json", "analysis.txt", "changes.json"):
        src = os.path.join(args.distilled, name)
        if os.path.exists(src):
            with open(src, "rb") as a, open(
                    os.path.join(args.out, name), "wb") as b:
                b.write(a.read())

    try:
        commit = subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True,
            cwd=os.path.dirname(os.path.abspath(__file__))).stdout.strip()
    except OSError:
        commit = None
    files = {}
    for root, _dirs, names in os.walk(args.out):
        for n in sorted(names):
            if n == "MANIFEST.json":
                continue
            p = os.path.join(root, n)
            files[os.path.relpath(p, args.out)] = {
                "bytes": os.path.getsize(p), "sha256": sha256(p)}
    manifest = {
        "window": {"first": lo, "last": hi},
        "samples": sum(counts.values()),
        "errors": errors,
        "devices": {
            "{}:{}".format(v, d): n
            for (v, d), n in sorted(counts.items())},
        "generator": "queues/scripts/release.py",
        "generator_commit": commit,
        "files": files,
    }
    with open(os.path.join(args.out, "MANIFEST.json"), "w") as f:
        json.dump(manifest, f, indent=1, sort_keys=True)
    print("\n{} samples, {} errors, {} devices, {} .. {}".format(
        manifest["samples"], errors, len(counts), lo, hi))
    print("wrote", os.path.join(args.out, "MANIFEST.json"))


if __name__ == "__main__":
    main()
