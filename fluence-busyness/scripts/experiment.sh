#!/bin/bash
# One busy-ness level against Fluence: paired arms over a sampled depth plan.
#
#   PLAN=../busyness/plans/today.csv LEVEL=today OUT=results \
#       bash scripts/experiment.sh
#
# The Kubernetes twin of ../busyness/scripts/experiment.sh: the depth comes
# from the same committed plan, one seeded draw per trial, the SAME draw for
# both arms, arm order shuffled per trial. Raw pod JSON and the sidecar log
# are the record; analyze.py derives everything else.
#
# Resumes: a trial whose raw JSON already exists is never re-run.
set -u
cd "$(dirname "$0")/.."

PLAN="${PLAN:?set PLAN=../busyness/plans/<level>.csv}"
LEVEL="${LEVEL:?set LEVEL=<level name>}"
OUT="${OUT:-results}"
SIZE="${SIZE:-4}"            # pods per gang (1 scout/producer + SIZE-1 workers)
SERVICE="${SERVICE:-0.1}"    # seconds per queued task the mock queue executes at
REPORT="${REPORT:-0.8}"      # seconds per queued task the trial is recorded at:
                             # the real device drained its deepest probed
                             # queue at 10 tasks in under 8 seconds, 0.8 s
                             # per task. The remaining wait (REPORT - SERVICE)
                             # x depth is deterministic time in the mock
                             # queue, added to the record instead of slept;
                             # analyze.py applies it from meta.csv, never
                             # from a constant of its own.
OVERHEAD="${OVERHEAD:-5}"    # vendor wait at depth 0 the pods execute, sized
                             # to sit above the kubelet's one-second reporting
                             # of container times. The trial is recorded at
                             # the plan's drawn overhead (measured 0.7-4 s
                             # empty-queue range): the difference is
                             # deterministic mock-queue time, carried in
                             # meta.csv as report_overhead and applied by
                             # analyze.py from there, never from a constant
                             # of its own.
WORK="${WORK:-5}"            # seconds of classical work
POLL="${POLL:-2}"            # sidecar poll interval (the image bakes 30)
GRACE="${GRACE:-300}"        # per-trial slack on top of wait+work
NAMESPACE="${NAMESPACE:-default}"
SIDECAR="fluence-sidecar"

say() { echo "[$(date +%H:%M:%S)] $*" >&2; }
k() { kubectl -n "$NAMESPACE" "$@"; }

mkdir -p "$OUT/raw" "$OUT/logs"

kubectl get nodes >/dev/null || { say "no cluster"; exit 1; }
kubectl get deployment fluence -n kube-system >/dev/null 2>&1 \
    || { say "fluence is not deployed (see setup.sh)"; exit 1; }
kubectl get configmap fluence-resources -n kube-system -o yaml 2>/dev/null \
    | grep -q "vendor: mock" \
    || { say "the mock qdevice is not in fluence-resources (see manifests/)"; exit 1; }

cleanup_trial() { # trial_id
    k delete pods,configmap -l "fb-trial-id=$1" --wait=true --timeout=120s \
        >/dev/null 2>&1 || true
    # Delete the PodGroups the webhook made for this gang (the worker gang is
    # named <group>, the scout's group-of-one <group>-scout). Fluence cancels a
    # gang's Fluxion allocations when the owning PodGroup is deleted, so
    # leaving them behind leaks qpu/core allocations and later trials stop
    # matching. Clear the finalizer first, the way the fluence README shows.
    for g in "$1" "$1-scout"; do
        k patch podgroup "$g" --type=merge -p '{"metadata":{"finalizers":null}}' \
            >/dev/null 2>&1 || true
        k delete podgroup "$g" --wait=false >/dev/null 2>&1 || true
    done
}

wait_gang_done() { # trial_id n timeout -> 0 done, 1 timed out
    local id="$1" n="$2" deadline=$(( $(date +%s) + $3 ))
    while [ "$(date +%s)" -lt "$deadline" ]; do
        local done
        done=$(k get pods -l "fb-trial-id=$id" \
            -o jsonpath='{range .items[*]}{.status.phase}{"\n"}{end}' 2>/dev/null \
            | grep -c "Succeeded")
        [ "$done" -ge "$n" ] && return 0
        # a Failed pod will never succeed; stop waiting on it
        k get pods -l "fb-trial-id=$id" -o jsonpath='{.items[*].status.phase}' \
            2>/dev/null | grep -q "Failed" && return 1
        sleep 2
    done
    return 1
}

one_arm() { # trial depth arm
    local trial="$1" depth="$2" arm="$3"
    local id="fb-${LEVEL}-t${trial}-${arm:0:1}"
    local raw="$OUT/raw/${LEVEL}-t${trial}-${arm}.json"
    if [ -s "$raw" ]; then
        say "t$trial $arm: already collected, skipping"
        return 0
    fi
    # integer wait budget for the timeout (the wait itself lives in the pods)
    local wait_s timeout to=0
    wait_s=$(python3 -c "print(int($OVERHEAD + $depth * $SERVICE + 0.999))")
    timeout=$(( wait_s + ${WORK%.*} + GRACE ))
    say "t$trial $arm: depth=$depth wait=${wait_s}s timeout=${timeout}s"
    cleanup_trial "$id"
    python3 scripts/render.py --level "$LEVEL" --trial "$trial" --arm "$arm" \
        --depth "$depth" --size "$SIZE" --service "$SERVICE" \
        --overhead "$OVERHEAD" --work "$WORK" --poll "$POLL" | k apply -f - >/dev/null \
        || { say "t$trial $arm: apply failed"; return 1; }
    wait_gang_done "$id" "$SIZE" "$timeout" || to=1
    # collect BEFORE deleting: the pod objects are the measurement
    k get pods -l "fb-trial-id=$id" -o json > "$raw.tmp" \
        && mv "$raw.tmp" "$raw" || say "t$trial $arm: collect failed"
    if [ "$arm" = coscheduled ]; then
        k logs "${id}-0" -c "$SIDECAR" > "$OUT/logs/${LEVEL}-t${trial}-${arm}-sidecar.log" 2>&1 \
            || say "t$trial $arm: no sidecar log"
    fi
    cleanup_trial "$id"
    if [ "$to" = 1 ]; then
        say "t$trial $arm: TIMED OUT (censored, the raw JSON records how far it got)"
        return 1
    fi
    return 0
}

META="$OUT/meta.csv"
[ -s "$META" ] || echo "level,trial,depth,size,service,report_service,overhead,report_overhead" > "$META"
note_meta() { # trial depth report_overhead
    grep -q "^$LEVEL,$1," "$META" \
        || echo "$LEVEL,$1,$2,$SIZE,$SERVICE,$REPORT,$OVERHEAD,$3" >> "$META"
}

rc=0
# plan columns: trial,depth,source_depth,source_quantile,overhead
while IFS=, read -r trial depth _sd _sq ohead _rest; do
    [ -n "$trial" ] || continue
    note_meta "$trial" "$depth" "${ohead:-$OVERHEAD}"
    for arm in $(printf 'baseline\ncoscheduled\n' | shuf); do
        one_arm "$trial" "$depth" "$arm" || rc=1
    done
done < <(tail -n +2 "$PLAN")
exit $rc
