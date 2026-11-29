# vendors/ - one coscheduled pair per vendor

The smallest experiment that answers "does the handoff work against each
real vendor API": a single pair per backend. The scout opens the session,
waits out whatever queue exists, memos the session id onto the held
classical job, and releases it. One row per vendor in `results/pairs.csv`:

    vendor, device, eventlog timestamps, vendor_wait_s, release_lat_s, session

plus the scout's full log (`results/scout-<vendor>.log`, the queue-position
series and session id) and the classical job's eventlog. This is mechanism
verification, not performance: no contention is needed, an idle device
proves the handoff fine.

## Run it

```bash
bash run.sh                        # mock only, free, the rehearsal
VENDORS="mock braket" bash run.sh  # braket defaults to the SV1 simulator (cents)
VENDORS="braket ionq ibm" bash run.sh
```

Paid vendors run only when named in `VENDORS`, one pair each. Defaults are
the cheapest device per vendor. On braket, ionq and ibm the released
classical runs one real QeMCMC step (`forte/qemcmc.py run --arm classical`)
with the scout's credential, so the row shows a circuit executing inside
the handoff, not a sleep; the step's record lands in
`results/qemcmc-<vendor>.jsonl`. Cost per step at the default 100 shots:
braket->Forte-1 $8.30, ionq direct $25.79, ibm ~$3.30, braket->SV1 cents.

Knobs: `STEPS` (default 1), `SHOTS` (100), `QUBITS` (6), and `MAX_USD`
(30) - raise `MAX_USD` along with the others or qemcmc refuses the run
after the session was already paid for. On mock the classical stays the
2-second sleep (there is no qemcmc path for it).

The classical can land on any rank, so `results/qemcmc-<vendor>.jsonl` is
written on whichever node ran it. When collecting evidence, gather from
every rank:

```bash
flux exec -r all sh -c "cat $PWD/results/qemcmc-*.jsonl 2>/dev/null" > all-steps.jsonl
```

## The two-doors comparison (optional, costs real money)

IonQ Forte-1 is reachable directly and through Braket. The same pair
through each door, same physical machine:

```bash
VENDORS="braket ionq" \
  BRAKET_DEVICE="arn:aws:braket:us-east-1::device/qpu/ionq/Forte-1" \
  IONQ_DEVICE="qpu.forte-1" bash run.sh
```

Compare `vendor_wait_s` against what `../queues/` was advertising for each
door at that minute. Check both vendors' pricing for a single session
before running this one.

## paired.sh - the scheduling comparison on real hardware (costs real money)

`run.sh` answers "does the handoff work". `paired.sh` answers "does
coscheduling save anything when the queue is real" - the claim
`../busyness/` makes statistically against a replayed distribution, made
once against hardware. Two arms, same circuit, same contention, same
allocation size:

| arm | what is submitted | who waits on the vendor |
|---|---|---|
| `baseline` | `flux submit -n$SIZE` running `qemcmc --arm baseline` | the job itself, holding all `$SIZE` cores |
| `coscheduled` | `flux submit --quantum-vendor` running `qemcmc --arm classical` | a one-core scout; the classical job is held and consumes nothing |

```bash
YES=1 bash paired.sh                      # braket -> Forte-1, 5 steps, 8 cores
YES=1 STEPS=3 FILLERS=0 bash paired.sh    # cheaper, rides the natural queue
YES=1 CONTROL=1 bash paired.sh            # the priority-only control
```

Without `YES=1` it prints the per-arm cost estimate and exits having
submitted nothing. It refuses to start if `FLUX_QUANTUM_MOCK` is set, since
a dry run would finish, look healthy and measure nothing. It asks the device
whether it is open before paying for a hold, because a Braket hybrid job
starts and reports ready whatever the QPU is doing. Rows already in
`results/paired/pairs.csv` are never re-run, so an interrupted campaign
resumes without paying twice.

`CONTROL=1` gives the baseline arm a hold of its own (`qemcmc --arm
coschedule`), so both arms hold the device the same way and differ only in
who holds the cores. The default pairing measures both effects together,
which is the real-world comparison; the control separates them.

Knobs: `SIZE` (8), `STEPS` (5), `SHOTS` (100), `QUBITS` (6), `FILLERS` (3),
`MAX_USD` (80, per arm), `TRIALS` (1), `ORDER`, `WALL` (180m),
`TASK_TIMEOUT` (3600), `WAIT_ONLINE` (0, seconds to poll for ONLINE). At $8.30 a task, `TRIALS=1` is deliberate: this is a
paired demonstration, not a sample.

Results land in `results/paired/`: `pairs.csv` (raw eventlog timestamps, one
row per arm per trial), one `.eventlog` and `.log` per job, and the chains'
own records gathered from every rank into `chain-gathered.jsonl`.
`scripts/analyze-paired.py` derives core-seconds held per arm, the vendor
wait, the release latency, and the per-trial saving; given the gathered
records it also prints each task's queue position and the device's
normal/priority counts, which is how you tell from outside whether the
hold's token did anything.

```bash
python3 scripts/analyze-paired.py results/paired/pairs.csv \
    results/paired/chain-gathered.jsonl
```

## Notes

- IBM sessions are a paid-plan feature; with an open-plan token the ibm row
  records whatever the account allows (and says so in the scout log).
- Credentials are read by the backends as the submitting user, nothing is
  configured system-wide: AWS credentials for braket, `IONQ_API_KEY` for
  ionq, the four `<resource>_QRMI_IBM_QCS_*` variables for ibm (`QRS` on
  qrmi installs that predate the quantum-compute-service rename; the submit
  refusal names the exact spelling the installed qrmi reads).
- The ibm step needs `pip install 'qrmi[ibm]'` (python 3.11+) wherever the
  classical job runs: the circuit is transpiled client side against the
  target QRMI hands over, because IBM takes only ISA circuits. Keep the
  session mode at its default (batch, billed for hardware time only);
  dedicated bills the wall clock including the vendor queue wait.
- `MAX_USD` guards each step run, but IBM bills by runtime second with
  periodic reporting, so also set a cost limit on the PAYG instance itself.
