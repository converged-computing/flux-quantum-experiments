#!/bin/bash
# The paired comparison against a REAL device. COSTS REAL MONEY.
#
#   YES=1 bash paired.sh                       # braket -> Forte-1, 5 steps
#   YES=1 STEPS=3 FILLERS=0 bash paired.sh     # cheaper, uses the natural queue
#   YES=1 CONTROL=1 bash paired.sh             # the priority-only control
#
# vendors/run.sh answers "does the handoff work". This answers "does
# coscheduling save anything when the queue is real", which is the claim the
# mock replay in ../busyness/ makes statistically and this makes once against
# hardware. Same circuit, same contention, same allocation size in both arms:
#
#   baseline     one job takes SIZE cores up front and holds them while its
#                own task waits in the vendor's public queue. No scout, no
#                hold, no priority: what a user does today.
#   coscheduled  flux submit --quantum-vendor splits the submission. A
#                one-core scout opens the hold and waits; the SIZE-core
#                classical job is held, consuming nothing, until the scout
#                memos the session and releases it.
#
# The difference between the two arms' alloc-to-finish spans, at SIZE cores,
# is the saving. Raw timestamps only, one row per arm per trial;
# scripts/analyze-paired.py derives everything else.
#
# CONTROL=1 runs the baseline arm with the hold as well (qemcmc --arm
# coschedule), so both arms hold the device the same way and differ only in
# who holds the cores. That separates "the hold got us priority" from "the
# hold let the cores go", which the default pairing measures together.
#
# At $8.30 a task this is a demonstration, not a sample. TRIALS exists, but
# the default is 1 on purpose. Rows already in the CSV are never re-run, so
# an interrupted campaign resumes without paying twice.
set -u
cd "$(dirname "$0")"

VENDOR="${VENDOR:-braket}"
DEVICE="${DEVICE:-arn:aws:braket:us-east-1::device/qpu/ionq/Forte-1}"
SIZE="${SIZE:-8}"              # classical allocation, cores
STEPS="${STEPS:-5}"            # quantum calls in the chain
SHOTS="${SHOTS:-100}"
QUBITS="${QUBITS:-6}"
FILLERS="${FILLERS:-3}"        # tasks kept waiting in the public queue
FILLER_SHOTS="${FILLER_SHOTS:-10}"
MAX_USD="${MAX_USD:-80}"       # per arm, qemcmc refuses over this
TASK_TIMEOUT="${TASK_TIMEOUT:-3600}"   # per quantum task, seconds
HOLD_SECONDS="${HOLD_SECONDS:-3600}"
WALL="${WALL:-180m}"           # flux walltime for the classical half
TIMEOUT="${TIMEOUT:-11000}"    # how long to wait on a job, seconds
TRIALS="${TRIALS:-1}"
ORDER="${ORDER:-baseline coscheduled}"
CONTROL="${CONTROL:-0}"
OUT="${OUT:-results/paired/pairs.csv}"
FORTE="$(cd ../forte && pwd)"
Q="$FORTE/qemcmc.py"
RES="$PWD/$(dirname "$OUT")"

say() { echo "[$(date +%H:%M:%S)] $*" >&2; }
ev()  { flux job eventlog "$1" 2>/dev/null | awk -v e="$2" '$2==e {print $1; exit}'; }
memo_ts() {
    flux job eventlog "$1" 2>/dev/null | awk '$2=="memo" && /quantum_session/ {print $1; exit}'
}
keep() { # jobid tag -> its eventlog and output, the evidence for the row
    flux job eventlog "$1" > "$RES/$2.eventlog" 2>&1
    flux job attach   "$1" > "$RES/$2.log" 2>&1
}
cancel_jobs() {
    local id
    for id in "$@"; do
        [ -n "$id" ] || continue
        flux cancel "$id" >/dev/null 2>&1
        flux job wait-event -t 60 "$id" clean >/dev/null 2>&1
    done
}

## ---------------------------------------------------------------- preflight
# FLUX_QUANTUM_MOCK makes every submit a dry run to the simulator. The run
# would finish, look healthy, and mean nothing: the C7 ionq rows are exactly
# that mistake. Refuse rather than warn.
if [ -n "${FLUX_QUANTUM_MOCK:-}" ]; then
    echo "FLUX_QUANTUM_MOCK is set: every submit would be a dry run to the" >&2
    echo "simulator and this experiment would measure nothing. unset it." >&2
    exit 1
fi
flux resource list >/dev/null || { echo "no flux instance" >&2; exit 1; }
flux submit --help 2>&1 | grep -q -- --quantum-vendor \
    || { echo "flux-quantum CLI plugin is not loaded" >&2; exit 1; }
# an IAM role carries credentials but no region, and the backend's probe
# needs one: take it from the device ARN, else us-east-1
if [ "$VENDOR" = braket ] && [ -z "${AWS_DEFAULT_REGION:-}" ] \
   && [ -z "${AWS_REGION:-}" ]; then
    AWS_DEFAULT_REGION=$(echo "$DEVICE" | cut -d: -f4)
    export AWS_DEFAULT_REGION="${AWS_DEFAULT_REGION:-us-east-1}"
    say "AWS_DEFAULT_REGION unset, using $AWS_DEFAULT_REGION"
fi

mkdir -p "$RES"

# Ask the device first, and believe the stricter of the two answers it gives.
# qemcmc's `open` comes from the declared execution windows, and a device can
# be inside its window and still report OFFLINE: C8 hit exactly that on
# Forte-1 and CreateJob refused with DeviceOfflineException. That refusal is
# free and immediate, so an OFFLINE device costs nothing but a wasted
# submission - the expensive case is the opposite one, a device reporting
# ONLINE whose queue is not moving, where the hold is created and bills while
# the task waits (C7's Forte-Enterprise-1 row: one step, 7,425 s). Neither
# the window nor the status can see that one, which is what MAX_USD and the
# task timeout are for. WAIT_ONLINE=<seconds> polls instead of giving up:
# Forte-1 is normally ONLINE around the clock, so an OFFLINE reading is an
# outage to wait out rather than a window to schedule around.
taking_work() {
    local state rc
    state=$(python3 "$Q" status --path "$VENDOR" --device "$DEVICE" 2>&1); rc=$?
    echo "$state" >&2
    [ "$rc" = 0 ] || return 1
    echo "$state" | grep -qE '"status": *"(ONLINE|available)"'
}
if ! taking_work; then
    waited=0
    while [ "$waited" -lt "${WAIT_ONLINE:-0}" ]; do
        say "not taking work; waiting (${waited}s of ${WAIT_ONLINE}s)"
        sleep 60; waited=$((waited + 60))
        taking_work && break
    done
    if ! taking_work; then
        say "the device is not taking work (status above). the execution"
        say "window may be open while the service reports OFFLINE: paying for"
        say "a hold now means paying it while the tasks queue. wait for"
        say "ONLINE, set WAIT_ONLINE=<seconds> to poll, or FORCE=1 to submit"
        say "anyway."
        [ "${FORCE:-0}" = 1 ] || exit 3
    fi
fi

say "cost of one arm:"
python3 "$Q" estimate --path "$VENDOR" --device "$DEVICE" --steps "$STEPS" \
    --shots "$SHOTS" --fillers "$FILLERS" --filler-shots "$FILLER_SHOTS" >&2 \
    || { say "could not estimate, refusing to run blind"; exit 1; }
say "that is PER ARM. this run is $TRIALS trial(s) x 2 arms."
if [ "${YES:-0}" != 1 ]; then
    say "set YES=1 to run. nothing submitted."
    exit 0
fi

## -------------------------------------------------------------------- arms
HDR="exp,arm,vendor,device,trial,size,steps,shots,fillers,t0,submit,priority,alloc,start,finish,scout_start,scout_finish,timedout,session"
have_row() { # arm trial -> 0 when the CSV already has it, so money is spent once
    [ -f "$OUT" ] || return 1
    awk -F, -v a="$1" -v t="$2" '$2==a && $5==t { found=1; exit } END { exit !found }' "$OUT"
}
emit() { echo "$*"; echo "$*" >> "$OUT"; }
if [ -s "$OUT" ]; then
    [ "$(head -1 "$OUT")" = "$HDR" ] || {
        say "REFUSING to resume from $OUT, its header does not match"; exit 1; }
    say "resuming from $OUT with $(( $(wc -l < "$OUT") - 1 )) row(s) done"
else
    echo "$HDR" > "$OUT"
fi

chain() { # arm trial -> the qemcmc command for the classical side
    local qarm="$1" tag="$2"
    # baseline submits with no credential, straight into the public queue.
    # classical reads the scout's credential out of the environment.
    # CONTROL=1 makes the baseline open its own hold instead, so the arms
    # differ only in who holds the cores.
    echo "python3 $Q run --path $VENDOR --device '$DEVICE' --arm $qarm \
--steps $STEPS --shots $SHOTS --qubits $QUBITS \
--fillers $FILLERS --filler-shots $FILLER_SHOTS \
--timeout $TASK_TIMEOUT --max-seconds $HOLD_SECONDS --max-usd $MAX_USD \
--out '$RES/chain-$tag.jsonl'"
}

trial() { # arm trial
    local arm="$1" t="$2" to=0 tag="$1-$2"
    local t0 submit priority alloc start finish s_start s_finish session=""
    submit=""; priority=""; alloc=""; start=""; finish=""; s_start=""; s_finish=""
    if have_row "$arm" "$t"; then
        say "skip $arm trial=$t, already measured (and already paid for)"
        return 0
    fi
    t0=$(date +%s.%N)
    case "$arm" in
    baseline)
        local qarm="baseline" main
        [ "$CONTROL" = 1 ] && qarm="coschedule"
        main=$(flux submit -n"$SIZE" -t "$WALL" --job-name="base-$t" \
            -- sh -c "$(chain "$qarm" "$tag")")
        say "baseline trial=$t job=$main (qemcmc --arm $qarm)"
        flux job wait-event -t "$TIMEOUT" "$main" clean </dev/null >/dev/null 2>&1 || to=1
        [ "$to" = 1 ] && { say "TIMEOUT, cancelling"; cancel_jobs "$main"; }
        submit=$(ev "$main" submit); alloc=$(ev "$main" alloc)
        start=$(ev "$main" start); finish=$(ev "$main" finish)
        keep "$main" "$tag-classical"
        ;;
    coscheduled)
        local err scout main
        err=$(mktemp)
        scout=$(flux submit --quantum-vendor "$VENDOR" --quantum-device "$DEVICE" \
            -n"$SIZE" -t "$WALL" --job-name="cos-$t" \
            -- sh -c "$(chain classical "$tag")" 2>"$err")
        main=$(grep -oE 'held classical job [0-9]+' "$err" | awk '{print $NF}')
        if [ -z "$main" ]; then
            say "no held classical job:"; cat "$err" >&2; rm -f "$err"; return 1
        fi
        rm -f "$err"
        say "coscheduled trial=$t scout=$scout classical=$main"
        flux job wait-event -t "$TIMEOUT" "$main" clean </dev/null >/dev/null 2>&1 || to=1
        [ "$to" = 0 ] && { flux job wait-event -t 600 "$scout" clean </dev/null >/dev/null 2>&1 || to=1; }
        [ "$to" = 1 ] && { say "TIMEOUT, cancelling pair"; cancel_jobs "$main" "$scout"; }
        submit=$(ev "$main" submit); priority=$(memo_ts "$main")
        alloc=$(ev "$main" alloc); start=$(ev "$main" start); finish=$(ev "$main" finish)
        s_start=$(ev "$scout" start); s_finish=$(ev "$scout" finish)
        session=$(flux job attach "$scout" 2>/dev/null \
            | grep -oE 'session=[^ ]+' | head -1 | cut -d= -f2)
        keep "$main" "$tag-classical"
        keep "$scout" "$tag-scout"
        ;;
    esac
    [ "$to" = 1 ] && say "CENSORED $arm trial=$t"
    emit "paired,$arm,$VENDOR,$DEVICE,$t,$SIZE,$STEPS,$SHOTS,$FILLERS,$t0,$submit,$priority,$alloc,$start,$finish,$s_start,$s_finish,$to,${session:-}"
}

rc=0
for t in $(seq 1 "$TRIALS"); do
    for arm in $ORDER; do
        trial "$arm" "$t" || rc=1
    done
done

# the chain writes its record on whichever node ran it
flux exec -r all sh -c "cat $RES/chain-*.jsonl 2>/dev/null" \
    > "$RES/chain-gathered.jsonl" 2>/dev/null
say "records: $RES/chain-gathered.jsonl"
echo
python3 scripts/analyze-paired.py "$OUT" "$RES/chain-gathered.jsonl" || true
exit $rc
