#!/bin/bash
# The whole Fluence busy-ness campaign: every level from the shared plans,
# then analysis and the figure.
#
#   bash run.sh                 # all five levels, ~2-3 h on a kind cluster
#   LEVELS="idle today" bash run.sh
#
# Needs: the cluster from setup.sh, and the committed plans in
# ../busyness/plans (the SAME pre-registered draws the Flux sweep ran, so
# the two resource managers replay identical inputs). Everything is free:
# the vendor is the mock, the depths are draws from 42 days of real queue
# observations.
set -eu
cd "$(dirname "$0")"

# Everything (stdout + stderr, every trial's progress lines from
# experiment.sh) also goes to a log file, so a failure mid-campaign can be
# read after the fact.
mkdir -p logs
LOG="logs/run-$(date +%Y%m%d-%H%M%S).log"
ln -sf "$(basename "$LOG")" logs/run-latest.log
exec > >(tee "$LOG") 2>&1
echo "[run] logging to $LOG" >&2

PLANS="${PLANS:-../busyness/plans}"
LEVELS="${LEVELS:-idle today x2 x5 x10}"

[ -f "$PLANS/meta.json" ] || { echo "no plans at $PLANS (see ../busyness)"; exit 1; }
mkdir -p results
# record which plans these results replay
cp "$PLANS/meta.json" results/plans-meta.json

rc=0
for level in $LEVELS; do
    plan="$PLANS/$level.csv"
    [ -f "$plan" ] || { echo "no plan for level $level"; rc=1; continue; }
    echo "=== level: $level ==="
    PLAN="$plan" LEVEL="$level" OUT=results bash scripts/experiment.sh || rc=1
done

python3 scripts/analyze.py results | tee results/summary.txt
python3 scripts/plot.py results -o results/held-vs-busyness.png || true
exit $rc
