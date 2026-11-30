#!/bin/bash
# Stand up the kind cluster and Fluence (with the mock provider) for the
# busy-ness sweep, gated at every step. Run from this directory:
#
#   FLUENCE=/path/to/fluence bash setup.sh
#
# FLUENCE must be a checkout of the fluence repo on the mock-provider
# branch (the sidecar image is built from it, so the mock provider is in
# the image the webhook injects).
set -eu
cd "$(dirname "$0")"

FLUENCE="${FLUENCE:-../../fluence}"
CLUSTER="${CLUSTER:-fluence-busyness}"
SIDECAR_IMG="${SIDECAR_IMG:-ghcr.io/converged-computing/fluence-sidecar:latest}"

say() { echo "[setup] $*" >&2; }
need() { command -v "$1" >/dev/null || { say "$1 is required"; exit 1; }; }
need kind; need kubectl; need docker

[ -d "$FLUENCE/python/fluence/providers" ] \
    || { say "FLUENCE=$FLUENCE is not a fluence checkout"; exit 1; }
[ -f "$FLUENCE/python/fluence/providers/mock.py" ] \
    || { say "$FLUENCE lacks the mock provider; check out the mock-provider branch"; exit 1; }

say "=== 1. kind cluster ($CLUSTER), with the gang-scheduling feature gates ==="
kind get clusters 2>/dev/null | grep -qx "$CLUSTER" \
    || kind create cluster --name "$CLUSTER" --config "$FLUENCE/deploy/kind-config.yaml"
kubectl config use-context "kind-$CLUSTER" >/dev/null

say "=== 2. the sidecar image, built from $FLUENCE (carries the mock provider) ==="
docker build -t "$SIDECAR_IMG" "$FLUENCE/python"
kind load docker-image --name "$CLUSTER" "$SIDECAR_IMG"

say "=== 3. fluence scheduler + resources add-on ==="
kubectl apply -f "$FLUENCE/deploy/fluence.yaml"
kubectl apply -f "$FLUENCE/deploy/fluence-resources.yaml"

say "=== 4. the mock qdevice (overwrites the resource graph) ==="
kubectl apply -f manifests/resources-mock.yaml
kubectl rollout restart deployment/fluence -n kube-system
kubectl rollout status deployment/fluence -n kube-system --timeout=180s

say "=== 5. GATE: placement smoke, one ungated mock pod ==="
python3 scripts/render.py --level smoke --trial 0 --arm coscheduled \
    --depth 2 --size 2 --service 0.1 --overhead 2 --work 2 | kubectl apply -f -
deadline=$(( $(date +%s) + 240 ))
ok=0
while [ "$(date +%s)" -lt "$deadline" ]; do
    n=$(kubectl get pods -l fb-trial-id=fb-smoke-t0-c \
        -o jsonpath='{range .items[*]}{.status.phase}{"\n"}{end}' 2>/dev/null \
        | grep -c Succeeded || true)
    [ "$n" -ge 2 ] && ok=1 && break
    sleep 3
done
kubectl logs fb-smoke-t0-c-0 -c fluence-sidecar 2>/dev/null | tail -5 || true
kubectl delete pods,configmap -l fb-trial-id=fb-smoke-t0-c --wait=false >/dev/null 2>&1 || true
[ "$ok" = 1 ] || { say "FAIL: the smoke gang did not complete; see the sidecar log above"; exit 1; }
say "PASS: scout fabricated a mock task, workers ungated and completed"
say "setup done; now: bash run.sh"
