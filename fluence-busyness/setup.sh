#!/bin/bash
# Stand up the kind cluster and Fluence (with the mock provider) for the
# busy-ness sweep, gated at every step. Run from this directory:
#
#   FLUENCE=/path/to/fluence bash setup.sh
#
# FLUENCE must be a checkout of the fluence repo on the mock-provider
# branch: BOTH images are built from it - the sidecar (carries the mock
# provider) and the scheduler/webhook (carries the pull-policy knob and
# injects the sidecar). Local-only tags plus IfNotPresent keep the deployed
# :latest images on ghcr from silently replacing the kind-loaded builds,
# which is how an experiment ends up running a sidecar without the provider
# it was built to test.
set -eu
cd "$(dirname "$0")"

FLUENCE="${FLUENCE:-../../fluence}"
CLUSTER="${CLUSTER:-fluence-busyness}"
FLUENCE_IMG="${FLUENCE_IMG:-fluence:busyness}"
SIDECAR_IMG="${SIDECAR_IMG:-fluence-sidecar:busyness}"

say() { echo "[setup] $*" >&2; }
need() { command -v "$1" >/dev/null || { say "$1 is required"; exit 1; }; }
need kind; need kubectl; need docker

[ -f "$FLUENCE/python/fluence/providers/mock.py" ] \
    || { say "$FLUENCE lacks the mock provider; check out the mock-provider branch"; exit 1; }
grep -q "FLUENCE_SIDECAR_PULL_POLICY" "$FLUENCE/pkg/webhook/handlers/quantum.go" \
    || { say "$FLUENCE lacks the sidecar pull-policy knob; check out the mock-provider branch"; exit 1; }

say "=== 1. kind cluster ($CLUSTER), with the gang-scheduling feature gates ==="
kind get clusters 2>/dev/null | grep -qx "$CLUSTER" \
    || kind create cluster --name "$CLUSTER" --config "$FLUENCE/deploy/kind-config.yaml"
kubectl config use-context "kind-$CLUSTER" >/dev/null

say "=== 2. images, built from $FLUENCE and loaded into kind ==="
docker build -t "$FLUENCE_IMG" "$FLUENCE"
docker build -t "$SIDECAR_IMG" -f "$FLUENCE/python/Dockerfile" "$FLUENCE/python"
kind load docker-image --name "$CLUSTER" "$FLUENCE_IMG" "$SIDECAR_IMG"

say "=== 3. fluence scheduler + webhook + resources add-on ==="
kubectl apply -f "$FLUENCE/deploy/fluence.yaml"
kubectl apply -f "$FLUENCE/deploy/fluence-resources.yaml"
# point both deployments at the kind-loaded builds, never the registry
kubectl -n kube-system set image deployment/fluence fluence="$FLUENCE_IMG"
kubectl -n kube-system set image deployment/fluence-webhook webhook="$FLUENCE_IMG"
kubectl -n kube-system patch deployment fluence --type merge -p \
    '{"spec":{"template":{"spec":{"containers":[{"name":"fluence","imagePullPolicy":"IfNotPresent"}]}}}}'
kubectl -n kube-system patch deployment fluence-webhook --type merge -p \
    '{"spec":{"template":{"spec":{"containers":[{"name":"webhook","imagePullPolicy":"IfNotPresent"}]}}}}'
kubectl -n kube-system set env deployment/fluence-webhook \
    FLUENCE_SIDECAR_IMAGE="$SIDECAR_IMG" FLUENCE_SIDECAR_PULL_POLICY=IfNotPresent

say "=== 4. the mock qdevice (overwrites the resource graph) ==="
kubectl apply -f manifests/resources-mock.yaml
for d in fluence fluence-webhook; do
    kubectl -n kube-system rollout restart "deployment/$d"
    kubectl -n kube-system rollout status "deployment/$d" --timeout=180s
done

say "=== 5. GATE: placement smoke, one small coscheduled gang ==="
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
say "--- sidecar's account:"
kubectl logs fb-smoke-t0-c-0 -c fluence-sidecar 2>/dev/null | tail -6 || true
kubectl delete pods,configmap -l fb-trial-id=fb-smoke-t0-c --wait=false >/dev/null 2>&1 || true
[ "$ok" = 1 ] || { say "FAIL: the smoke gang did not complete; see the sidecar log above"; exit 1; }
say "PASS: the scout fabricated a mock task, the workers ungated and completed"
say "setup done; now: bash run.sh"
