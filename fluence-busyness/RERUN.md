# Re-running the sweep at the recorded rate

The campaign replays the same pre-registered plans as the Flux sweep
(seed 20261128). The plans now carry a drawn per-trial overhead column,
and the harness records every trial at the measured service rate
(executes 0.1 s/task and a 5 s overhead, records 0.8 s/task and the
drawn 0.7-4 s value through meta.csv).

The plans already exist: the Flux campaign generated
`../busyness/plans-recorded-20261128/`. Each row ends with the drawn
overhead, for example `1,9,9.0,0.6896,3.80`.

## Steps

```console
# the kind cluster with fluence and the mock qdevice
bash setup.sh

# keep the published results out of the way (run.sh writes to results/)
mv results results-pre-recorded

# the campaign, all five levels, ~2-3 h
PLANS=../busyness/plans-recorded-20261128 bash run.sh
```

## Checking the record

`results/meta.csv` should hold 100 rows after the header
`level,trial,depth,size,service,report_service,overhead,report_overhead`,
each ending `...,0.1,0.8,5,<drawn value>`: the executed service and
overhead, the recorded service, and the plan's drawn overhead. The
analyzer and the figure generator apply the recording rule from these
columns, never from constants of their own.

## Paper numbers and the figure

```console
python3 scripts/analyze.py results
cd ../figures && python3 fig-fluence.py
```

`figures/out/fluence.tex` replaces the paper's `images/fluence.tex`
(both panels; only panel b changes). The three Kubernetes numbers in the
Results "Simulated Contention" paragraph come from the analyze output.
The old standalone `images/fluence-busyness.tex` is not referenced by
the paper and can be removed from the project.
