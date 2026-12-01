#!/usr/bin/env python3
"""Render the gang for one trial of one arm, as YAML on stdout.

    render.py --level today --trial 3 --arm coscheduled --depth 41 \
              --size 4 --service 0.1 --overhead 5 --work 5

Both arms are a gang of --size pods scheduled by Fluence; the one
difference is the quantum coordination.

  baseline      plain fluence gang. Pod 0 "submits" and sleeps the drawn
                wait; workers idle the same wait, then work. Nothing is
                gated: this is what an ungated gang does around a vendor
                queue.
  coscheduled   shared-coordination quantum gang. Pod 0 is the scout (the
                webhook adds the sidecar; the mock provider fabricates the
                task), workers are gated and ungated when the mock queue
                drains, then work.

The drawn depth travels on a per-trial ConfigMap. The scout's app container
declares the three FLUENCE_MOCK_* variables with valueFrom/configMapKeyRef,
which is the exact shape the webhook propagates onto the sidecar.

Names must be DNS-safe and unique per (level, trial, arm):
fb-<level>-t<trial>-<b|c>. Everything is labeled for collection:
fb-trial-id=<that name>, fb-role=scout|worker.
"""

import argparse
import sys

QPU = "fluxion.flux-framework.org/qpu"
GROUP_LABEL = "fluence.flux-framework.org/group"
PREFIX = "fluence.flux-framework.org"


def pod(name, trial_id, role, index, args, command, quantum, group, size):
    annotations = {
        f"{PREFIX}/group-size": str(size),
        "batch.kubernetes.io/job-completion-index": str(index),
    }
    if quantum:
        annotations[f"{PREFIX}/coordination"] = "shared"
    env = ""
    if quantum and role == "scout":
        # valueFrom/configMapKeyRef is what the webhook propagates onto the
        # sidecar, where the mock provider reads it. FLUENCE_POLL_INTERVAL
        # rides along because the sidecar IMAGE ships 30 (polite to real,
        # billed vendor status APIs), which would put up to 30s of pure
        # detection latency on every gang; against the in-process mock a
        # poll is free, so the trials use the documented default.
        env = f"""
      env:
        - name: FLUENCE_MOCK_QUEUE
          valueFrom: {{configMapKeyRef: {{name: {trial_id}, key: queue}}}}
        - name: FLUENCE_MOCK_SERVICE_TIME
          valueFrom: {{configMapKeyRef: {{name: {trial_id}, key: service}}}}
        - name: FLUENCE_MOCK_BASE_OVERHEAD
          valueFrom: {{configMapKeyRef: {{name: {trial_id}, key: overhead}}}}
        - name: FLUENCE_POLL_INTERVAL
          valueFrom: {{configMapKeyRef: {{name: {trial_id}, key: poll}}}}"""
    resources = ""
    if quantum:
        resources = f"""
      resources:
        requests: {{{QPU}: "1"}}
        limits:   {{{QPU}: "1"}}"""
    annotation_lines = "\n".join(
        f"    {k}: \"{v}\"" for k, v in annotations.items()
    )
    return f"""---
apiVersion: v1
kind: Pod
metadata:
  name: {name}
  labels:
    app: fb
    fb-trial-id: {trial_id}
    fb-role: {role}
    fb-arm: {args.arm}
    fb-level: {args.level}
    fb-trial: "{args.trial}"
    {GROUP_LABEL}: {group}
  annotations:
{annotation_lines}
spec:
  schedulerName: fluence
  restartPolicy: Never
  containers:
    - name: app
      image: busybox
      command: ["sh", "-c", "{command}"]{env}{resources}
"""


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--level", required=True)
    ap.add_argument("--trial", type=int, required=True)
    ap.add_argument("--arm", required=True, choices=("baseline", "coscheduled"))
    ap.add_argument("--depth", type=float, required=True)
    ap.add_argument("--size", type=int, default=4)
    ap.add_argument("--service", type=float, default=0.1)
    ap.add_argument("--overhead", type=float, default=5.0)
    ap.add_argument("--work", type=float, default=5.0)
    ap.add_argument("--poll", type=int, default=2,
                    help="sidecar FLUENCE_POLL_INTERVAL (the image bakes 30)")
    args = ap.parse_args()

    wait = args.overhead + args.depth * args.service
    trial_id = "fb-{}-t{}-{}".format(args.level, args.trial, args.arm[0])
    group = trial_id
    quantum = args.arm == "coscheduled"

    out = [
        f"""apiVersion: v1
kind: ConfigMap
metadata:
  name: {trial_id}
  labels: {{app: fb, fb-trial-id: {trial_id}}}
data:
  queue: "{args.depth:g}"
  service: "{args.service:g}"
  overhead: "{args.overhead:g}"
  poll: "{args.poll}"
"""
    ]
    for i in range(args.size):
        role = "scout" if i == 0 else "worker"
        if quantum:
            # the scout's app has nothing to run (the sidecar holds the pod
            # and the mock provider is the "submission"); workers run once
            # ungated
            command = "sleep 1" if i == 0 else f"echo working; sleep {args.work:g}"
        else:
            # pod 0 waits out the queue; the workers idle the same wait
            # because nothing gates them, then work
            command = (
                f"echo waiting {wait:g}s; sleep {wait:g}"
                if i == 0
                else f"echo idling {wait:g}s; sleep {wait:g}; echo working; sleep {args.work:g}"
            )
        out.append(
            pod(
                f"{trial_id}-{i}",
                trial_id,
                role,
                i,
                args,
                command,
                quantum,
                group,
                args.size,
            )
        )
    sys.stdout.write("".join(out))


if __name__ == "__main__":
    main()
