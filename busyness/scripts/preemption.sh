#!/bin/bash
# One busy-ness level for the backfill arm: the pair waits out the drawn
# depth while preemptible fillers run on its reserved cores.
#
#   PLAN=plans-preemption/today.csv LEVEL=today \
#       OUT=results-preemption/today.csv \
#       FOUT=results-preemption/fillers-today.csv \
#       bash scripts/preemption.sh
#
# Trial mechanics follow scripts/experiment.sh (the coscheduled arm), with
# one addition: once the scout is up, fillers submitted as preemptible cover
# the classical request. The classical takes all but two cores and the scout
# one, so a two-core filler fits nowhere except the reserved space, and every
# second a filler runs before the release is reserved time reclaimed. At
# release the jobtap plugin preempts the fillers and the classical starts.
# Raw timestamps only; analyze_preemption.py derives everything else.
set -u
export FLUX_QUANTUM_MOCK=1

PLAN="${PLAN:?set PLAN=plans-preemption/<level>.csv}"
LEVEL="${LEVEL:?set LEVEL=<level name>}"
OUT="${OUT:-}"
FOUT="${FOUT:-}"
SERVICE="${SERVICE:-0.05}"   # seconds per queued task the mock queue executes at
REPORT="${REPORT:-0.8}"      # seconds per queued task the trial is recorded at:
                             # the real device drained its deepest probed
                             # queue at 10 tasks in under 8 seconds, 0.8 s
                             # per task. The remaining wait (REPORT - SERVICE)
                             # x depth is deterministic time in the mock
                             # queue, so it is added to the record instead of
                             # slept; analyze_preemption.py applies it from
                             # this column, never from a constant of its own.
OVERHEAD="${OVERHEAD:-2}"    # vendor wait at depth 0, used only when the plan
                             # has no overhead column; plans drawn by
                             # sample.py carry one per trial, drawn from the
                             # measured 0.7-4 s empty-queue range, and it is
                             # slept for real (seconds, nothing to add back)
WORK="${WORK:-5}"            # seconds of classical work
POLL="${POLL:-2}"            # seconds between vendor status polls
TIMEOUT="${TIMEOUT:-900}"
FRESH="${FRESH:-0}"
CORES="${CORES:-$(flux resource list -s all -no '{ncores}')}"
SIZE="${SIZE:-$((CORES - 2))}"      # classical request, leaves scout + one
FILLER_CORES="${FILLER_CORES:-2}"
FILLERS=$((SIZE / FILLER_CORES))

say() { echo "[$(date +%H:%M:%S)] $*" >&2; }
emit() {
    echo "$*"
    [ -n "$OUT" ] && echo "$*" >> "$OUT"
    return 0
}
femit() {
    [ -n "$FOUT" ] && echo "$*" >> "$FOUT"
    return 0
}
ev()  { flux job eventlog "$1" 2>/dev/null | awk -v e="$2" '$2==e {print $1; exit}'; }
preempt_ts() {
    flux job eventlog "$1" 2>/dev/null \
        | awk '$2=="exception" && /type="preempt"/ {print $1; exit}'
}
memo_ts() {
    flux job eventlog "$1" 2>/dev/null | awk '$2=="memo" && /quantum_session/ {print $1; exit}'
}
cancel_jobs() {
    local id
    for id in "$@"; do
        [ -n "$id" ] || continue
        flux cancel "$id" >/dev/null 2>&1
        flux job wait-event -t 30 "$id" clean >/dev/null 2>&1
    done
}
wait_clean() {
    flux job wait-event -t "$TIMEOUT" "$1" clean </dev/null >/dev/null 2>&1 && return 0
    say "TIMEOUT on $1 after ${TIMEOUT}s"; flux jobs -a >&2; return 1
}
drain() {
    for _ in $(seq 1 60); do
        flux jobs -no "{id}" 2>/dev/null | grep -q . || return 0
        sleep 2
    done
    say "WARNING instance did not drain"
}

HDR="exp,arm,level,depth,size,trial,t0,submit,priority,alloc,start,finish,scout_start,scout_finish,work_s,service,report_service,overhead,poll,timedout"
FHDR="level,depth,trial,filler,cores,submit,alloc,start,preempt,finish"
have_row() {
    [ -n "$OUT" ] && [ -f "$OUT" ] || return 1
    awk -F, -v l="$1" -v d="$2" -v t="$3" '
        $3 == l && $4 == d && $6 == t { found = 1; exit }
        END { exit !found }' "$OUT"
}
header() {
    if [ "$FRESH" = 1 ]; then
        [ -n "$OUT" ] && : > "$OUT"
        [ -n "$FOUT" ] && : > "$FOUT"
    fi
    if [ -n "$OUT" ] && [ -s "$OUT" ]; then
        [ "$(head -1 "$OUT")" = "$HDR" ] || {
            say "REFUSING to resume from $OUT, its header does not match"
            exit 1
        }
        say "resuming from $OUT with $(( $(wc -l < "$OUT") - 1 )) rows already done"
        echo "$HDR"
    else
        emit "$HDR"
    fi
    [ -n "$FOUT" ] && [ ! -s "$FOUT" ] && echo "$FHDR" >> "$FOUT"
    return 0
}

trial() { # depth trial overhead
    local depth="$1" t="$2" ohead="${3:-$OVERHEAD}" to=0
    local t0 err scout main f i
    local submit priority alloc start finish s_start s_finish
    submit=""; priority=""; alloc=""; start=""; finish=""; s_start=""; s_finish=""
    if have_row "$LEVEL" "$depth" "$t"; then
        say "skip backfill $LEVEL depth=$depth trial=$t, already measured"
        return 0
    fi
    t0=$(date +%s.%N)
    err=$(mktemp)
    scout=$(FLUX_QUANTUM_MOCK_QUEUE="$depth" \
        FLUX_QUANTUM_MOCK_SERVICE_TIME="$SERVICE" \
        FLUX_QUANTUM_MOCK_BASE_OVERHEAD="$ohead" \
        FLUX_QUANTUM_MOCK_POLL="$POLL" \
        flux submit --quantum-vendor mock \
        -n"$SIZE" -- sh -c "sleep $WORK; echo got \$QUANTUM_SESSION_ID" 2>"$err")
    main=$(grep -oE 'held classical job [0-9]+' "$err" | awk '{print $NF}')
    rm -f "$err"
    say "backfill $LEVEL depth=$depth trial=$t scout=$scout main=$main"
    [ -z "$main" ] && { say "no classical job"; return 1; }

    # the fillers go in once the pair is placed, so the only room they can
    # find is the reserved space
    flux job wait-event -t 60 "$scout" start >/dev/null 2>&1 \
        || say "WARNING scout never started"
    local fillers=()
    for i in $(seq 1 "$FILLERS"); do
        f=$(flux submit -n"$FILLER_CORES" --setattr=system.preemptible=1 \
            -t 30m -- sleep infinity)
        fillers+=("$f")
    done

    wait_clean "$main" || to=1
    [ "$to" = 0 ] && { wait_clean "$scout" || to=1; }
    submit=$(ev "$main" submit); priority=$(memo_ts "$main")
    alloc=$(ev "$main" alloc); start=$(ev "$main" start); finish=$(ev "$main" finish)
    s_start=$(ev "$scout" start); s_finish=$(ev "$scout" finish)
    [ "$to" = 1 ] && cancel_jobs "$main" "$scout"

    # the fillers were preempted at the release; one that was not is a
    # finding, so it is cancelled and its row shows no preempt time
    i=0
    for f in "${fillers[@]}"; do
        i=$((i + 1))
        flux job wait-event -t 60 "$f" clean </dev/null >/dev/null 2>&1 \
            || cancel_jobs "$f"
        femit "$LEVEL,$depth,$t,$i,$FILLER_CORES,$(ev "$f" submit),$(ev "$f" alloc),$(ev "$f" start),$(preempt_ts "$f"),$(ev "$f" finish)"
    done

    [ "$to" = 1 ] && say "CENSORED backfill $LEVEL depth=$depth trial=$t"
    emit "busy,backfill,$LEVEL,$depth,$SIZE,$t,$t0,$submit,$priority,$alloc,$start,$finish,$s_start,$s_finish,$WORK,$SERVICE,$REPORT,$ohead,$POLL,$to"
    drain
}

header
tail -n +2 "$PLAN" | while IFS=, read -r t depth _sd _sq ohead _rest; do
    trial "$depth" "$t" "$ohead" || exit 1
done || exit 1
say "level $LEVEL done"
