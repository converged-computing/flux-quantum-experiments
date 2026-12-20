# Releasing the queue dataset

The dataset is published on Zenodo. One Zenodo **version** is one bundle
built by `scripts/release.py`; the **concept DOI** always points at the
latest version, so the dataset can keep growing while every paper cites
the exact version its numbers came from.

## What a version contains

- `braket.csv.gz`, `ibm.csv.gz`, `ionq.csv.gz` — one row per one-minute
  sample, the vendor's own fields (Braket: tasks waiting by queue and
  status/operating window; IBM: pending jobs and operational state;
  IonQ: advertised average queue time and status). This is what a reader
  loads.
- `errors.csv.gz` — the failed collector calls, kept, never dropped.
- `raw/*.jsonl.gz` — every raw line verbatim, full vendor responses
  included, for provenance.
- `distribution.json`, `analysis.txt`, `changes.json` — the distilled
  views, frozen as released.
- `MANIFEST.json` — the window, per-device sample counts, error count,
  the generator commit, and a sha256 for every file. A bundle is
  self-describing: check the counts here against what the paper claims.

## Cutting a new version

1. Pull the newest days from the collector:

       bash ec2/pull.sh ubuntu@HOST

2. Refresh the distilled views (same sources the analysis always used):

       bash analyze.sh results-days/queues.jsonl results/queues.jsonl \
           results/queues results/ec2

3. Build the bundle:

       python3 scripts/release.py results-days/queues.jsonl \
           results/queues.jsonl results/queues results/ec2 \
           --out release/vN

   `--end 2026-12-01T00:00:00+00:00` cuts the window if the release
   should stop at a boundary rather than at the newest sample.

4. Check `release/vN/MANIFEST.json`: the window, the sample total, and
   the device list are what you expect to publish.

5. On Zenodo, open the existing record and choose **New version**.
   Upload the bundle's files, set the version string (`v2`, or the
   window's end date), and publish. The concept DOI is unchanged; the
   new version gets its own DOI.

6. Update `CITATION.cff` in the repository root if the version DOI is
   referenced there, and add a line to this file's history below.

## History

- **v1** — the window the ISC paper reports: 42.19 days, 13 devices,
  3 vendors, 653,074 rows (653,043 usable samples, 31 errors), 14
  October to 25 November 2026.
- **v2** — collection continued: 66.20 days, 13 devices, 3 vendors,
  1,091,931 rows (1,091,899 usable samples, 32 errors), 14 October to
  19 December 2026, cut at 20 December 00:00 UTC. ibm\_marrakesh was
  retired partway (last observation 15 December).
