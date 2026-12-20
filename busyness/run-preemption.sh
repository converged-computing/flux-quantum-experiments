#!/bin/bash
# The backfill arm of the busy-ness campaign: while a pair waits out the
# vendor queue, preemptible fillers run on its reserved cores, and the
# release preempts them. Measures how much of the reserved time the fillers
# reclaim and what the release costs with occupants in the way.
#
#   bash tests/integration/run-with-static-graph.sh 1 mock 2 \
#       bash flux-quantum-experiments/busyness/run-preemption.sh
#
# Same plan machinery as run.sh, drawn with the run 2 seed, so this arm
# answers over the same samples as the published sweep. Needs a fluxion
# with the preemptible overlay (the hold branch) and the jobtap plugin
# built with preemption; refuses to start without them.
set -eu
cd "$(dirname "$0")"

ROOT="${FLUX_QUANTUM_ROOT:-$(cd ../.. && pwd)}"
DEVICE="${DEVICE:-qpu/ionq/Forte-1}"
LEVELS="${LEVELS:-idle:0,today:1,x2:2,x5:5,x10:10}"
TRIALS="${TRIALS:-20}"
SEED="${SEED:-20261128}"
DIST="${DIST:-../queues/results/distribution.json}"
SETTLE="${SETTLE:-2}"
export FLUX_QUANTUM_MOCK=1
export FLUX_CLI_PLUGINPATH="$ROOT/cli-plugins"
export PYTHONPATH="$ROOT${PYTHONPATH:+:$PYTHONPATH}"

say() { echo "[$(date -u +%H:%M:%S)] $*"; }
die() { echo "ABORT: $*" >&2; exit 1; }

flux resource list >/dev/null || die "no flux instance"
CORES=$(flux resource list -s all -no '{ncores}')
export CORES

. "$ROOT/tests/integration/fluxion.sh"
ensure_fluxion || die "could not load fluxion"

# the arm is meaningless without the overlay: hold everything and see
# whether a preemptible job may still start
probe_hold=$(flux submit --setattr=system.hold=1 -n "$CORES" sleep 60)
probe_pre=$(flux submit --setattr=system.preemptible=1 -n1 true)
if ! flux job wait-event -t 10 "$probe_pre" start >/dev/null 2>&1; then
    flux cancel "$probe_hold" "$probe_pre" 2>/dev/null || true
    die "this fluxion has no preemptible overlay (need the hold branch)"
fi
flux cancel "$probe_hold" 2>/dev/null || true
flux job wait-event -t 10 "$probe_hold" clean >/dev/null 2>&1 || true

make -s -C "$ROOT/flux_quantum/jobtap" || die "jobtap build failed"
flux jobtap remove quantum.so >/dev/null 2>&1 || true
flux jobtap load "$ROOT/flux_quantum/jobtap/quantum.so" \
    vendors=mock total_cores="$CORES" reserve_cores=0 \
    protect_types="qpu" preempt=1 settle="$SETTLE" \
    || die "could not load the jobtap plugin with preemption"
say "cores=$CORES settle=${SETTLE}s seed=$SEED"

mkdir -p results-preemption
python3 scripts/sample.py --distribution "$DIST" --device "$DEVICE" \
    --levels "$LEVELS" --trials "$TRIALS" --seed "$SEED" --out plans-preemption

for plan in plans-preemption/*.csv; do
    level=$(basename "$plan" .csv)
    PLAN="$plan" LEVEL="$level" \
        OUT="results-preemption/$level.csv" \
        FOUT="results-preemption/fillers-$level.csv" \
        bash scripts/preemption.sh
done

python3 scripts/analyze_preemption.py results-preemption \
    | tee results-preemption/summary.txt
