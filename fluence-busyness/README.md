# fluence-busyness/ - Fluence coscheduling under sampled busy-ness

The live-device comparison of Fluence's quantum coscheduling against an
ungated gang measured noise, for the same reason the Flux campaign's
contention attempts did: nobody controls a public vendor queue, so no two
trials meet the same one. This experiment is the Kubernetes twin of
`../busyness/`: the queue is a mock whose wait is deterministic from a
drawn depth, the depths are draws from 42 days of measured vendor queues,
and both arms of every trial replay the *same* draw, so the draw's
variance cancels out of the contrast.

**The plans are shared.** This experiment reads `../busyness/plans/*.csv`
- the same committed, seeded, pre-registered draws the Flux sweep ran. Two
resource managers, one instrument, identical inputs.

## The mock vendor

`fluence.providers.mock` (fluence branch `mock-provider`) mirrors the Flux
side's mock backend down to the parameter names:

    wait = FLUENCE_MOCK_BASE_OVERHEAD + FLUENCE_MOCK_QUEUE * FLUENCE_MOCK_SERVICE_TIME

The sidecar fabricates the task at discovery, reports a queue position
that counts down as the mock queue drains, and ungates the workers when it
reaches the threshold. The per-trial depth travels on a per-trial
ConfigMap: the scout's app container declares the three variables with
`valueFrom: configMapKeyRef`, and the webhook propagates exactly
configMap-sourced env onto the sidecar (its existing, documented
behavior), where the provider reads them.

## Arms

Both arms are scheduled by Fluence and are gangs of `SIZE` pods, so the
one difference is the quantum coordination:

| arm | gang | what each pod does |
|---|---|---|
| `baseline` | plain fluence gang (no quantum annotations) | all pods start together; pod 0 "submits" and sleeps the drawn wait, workers idle the same wait, then work `WORK` s. This is what an ungated gang does around a vendor queue: every pod holds its slot through the wait. |
| `coscheduled` | shared-coordination quantum gang | pod 0 is the scout (sidecar + mock provider), workers are gated; the sidecar ungates them when the mock queue drains, they work `WORK` s and exit. The scout pod holds its one slot through the wait, like the Flux scout holds one core. |

The replayed quantity is the vendor wait (as in `../busyness/`); the
*measured* quantities are what the pods actually did around it, from the
kubelet's own timestamps: pod-seconds held per gang, and in the
coscheduled arm the real ungate-to-running latency, which is the overhead
Fluence's gating adds and the number the mock cannot fake.

## Design, inherited from ../busyness/

- paired draws (both arms replay the trial's depth)
- interleaved arm order per trial
- 20 trials x 5 levels (idle, today, x2, x5, x10) by default, all free
- medians with 95% bootstrap CIs; censored trials counted, never dropped
- service time is an assumption, stated and sweepable; pod-seconds saved
  are linear in it. The default here is SERVICE=0.1 (not 0.05) because
  kubelet timestamps have one-second resolution, and the analysis reports
  against the vendor wait in seconds so sweeps are comparable.

## Run it

```bash
bash setup.sh      # kind cluster + fluence (mock-provider branch) + mock qdevice; gates itself
bash run.sh        # every level from ../busyness/plans; analyze + plot
```

Or one level:

```bash
PLAN=../busyness/plans/today.csv LEVEL=today OUT=results/today \
  bash scripts/experiment.sh
python3 scripts/analyze.py results > results/summary.txt
python3 scripts/plot.py results -o results/held-vs-busyness.png
```

`run.sh` resumes: a trial whose raw pod JSON already exists is never
re-run.

## What lands where

- `results/raw/<level>-t<trial>-<arm>.json` - the gang's pods as the
  kubelet last saw them (every timestamp the analysis uses)
- `results/logs/<level>-t<trial>-<arm>-sidecar.log` - the sidecar's own
  account (task fabricated, positions, "task ready", ungate)
- `results/summary.txt`, `results/held-vs-busyness.png`

## Requirements

kind + kubectl + docker, and the fluence images built from the
`mock-provider` branch (setup.sh builds and loads them). No credentials,
no cost, no cluster beyond the laptop-sized kind one.
