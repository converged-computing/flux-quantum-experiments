#!/bin/bash
# The whole Flux busy-ness campaign under one throwaway instance: both
# seeds, both arms, every row recording the executed and reported service
# times (see scripts/experiment.sh). Each seed keeps its own plans and
# results directory.
#
#   bash tests/integration/run-with-static-graph.sh 2 mock 2 \
#       bash flux-quantum-experiments/busyness/run-full.sh
#
# The instance needs 9+ cores (the pair is 8 classical plus the scout).
set -eu
cd "$(dirname "$0")"

ROOT="${FLUX_QUANTUM_ROOT:-$(cd ../.. && pwd)}"
SEEDS="${SEEDS:-20261127 20261128}"
export FLUX_QUANTUM_MOCK=1
export FLUX_CLI_PLUGINPATH="$ROOT/cli-plugins"
export PYTHONPATH="$ROOT${PYTHONPATH:+:$PYTHONPATH}"

die() { echo "ABORT: $*" >&2; exit 1; }

flux resource list >/dev/null || die "no flux instance"
CORES=$(flux resource list -s all -no '{ncores}')
[ "$CORES" -ge 9 ] || die "need 9+ cores for an 8-core pair, have $CORES"

. "$ROOT/tests/integration/fluxion.sh"
ensure_fluxion || die "could not load fluxion"
make -s -C "$ROOT/flux_quantum/jobtap" || die "jobtap build failed"
flux jobtap remove quantum.so >/dev/null 2>&1 || true
flux jobtap load "$ROOT/flux_quantum/jobtap/quantum.so" \
    vendors=mock total_cores="$CORES" reserve_cores=0 \
    protect_types="qpu" preempt=1 settle=2 \
    || die "could not load the jobtap plugin"

# "recorded" so the earlier runs (results/, results-20261127/) stay put
for seed in $SEEDS; do
    SEED="$seed" PLANS="plans-recorded-$seed" RESULTS="results-recorded-$seed" \
        bash run.sh
done
