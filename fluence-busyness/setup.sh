#!/bin/bash
# Stand up kind + Fluence for the busy-ness sweep, following the fluence
# repo's own deployment flow (README "Deploy", .github/workflows/e2e-suite.yaml,
# test/e2e/quantum/setup.sh), gated at every step. Run from this directory:
#
#   FLUENCE=/path/to/fluence bash setup.sh
#
# FLUENCE must be a checkout of the fluence repo on the mock-provider branch:
# both images are built from it - the scheduler/webhook/device-plugin image
# (carries the sidecar pull-policy knob) and the sidecar image (carries the
# mock provider).
#
# What we take verbatim from the repo:
#   - kind node image kindest/node:v1.36.1 + deploy/kind-config.yaml
#     (gang-scheduling gates; kind >= v0.32.0 required)
#   - deploy/fluence-test.yaml: the local-image deployment, already pinned to
#     vanessa/fluence:test with imagePullPolicy Never, so we build that tag
#   - deploy/fluence-resources-test.yaml: the qpu add-on, ConfigMap + the
#     device-plugin DaemonSet. Without the device plugin no node advertises
#     fluxion.flux-framework.org/qpu and every quantum pod stays Pending.
#
# Our deltas, each marked below:
#   (a) the fluence-resources ConfigMap is overwritten with the mock backend
#   (b) the webhook gets the resources mount the test manifest omits; without
#       it only FLUXION_BACKEND is injected and the sidecar cannot route to a
#       provider (routing keys on qrmi_type)
#   (c) the sidecar image is our real python build (the test manifest uses
#       busybox), pull policy Never so the kind-loaded build is authoritative
set -eu
cd "$(dirname "$0")"

# Everything (stdout + stderr, including the failure diagnostics) also goes to
# a log file, so a failed run can be read after the fact.
mkdir -p logs
LOG="logs/setup-$(date +%Y%m%d-%H%M%S).log"
ln -sf "$(basename "$LOG")" logs/setup-latest.log
exec > >(tee "$LOG") 2>&1
echo "[setup] logging to $LOG" >&2

FLUENCE="${FLUENCE:-../../fluence}"
CLUSTER="${CLUSTER:-fluence-busyness}"
NODE_IMAGE="${NODE_IMAGE:-kindest/node:v1.36.1}"   # pinned by the fluence README/CI
IMG="vanessa/fluence:test"                          # the tag deploy/fluence-test.yaml pins
SIDECAR_IMG="${SIDECAR_IMG:-vanessa/fluence-sidecar:test}"
NS=kube-system

say() { echo "[setup] $*" >&2; }
need() { command -v "$1" >/dev/null || { say "$1 is required"; exit 1; }; }
need kind; need kubectl; need docker; need python3

[ -f "$FLUENCE/python/fluence/providers/mock.py" ] \
    || { say "$FLUENCE lacks the mock provider; check out the mock-provider branch"; exit 1; }
grep -q "FLUENCE_SIDECAR_PULL_POLICY" "$FLUENCE/pkg/webhook/handlers/quantum.go" \
    || { say "$FLUENCE lacks the sidecar pull-policy knob; check out the mock-provider branch"; exit 1; }

say "=== 1. kind cluster ($CLUSTER): $NODE_IMAGE + the repo's gang-gate config ==="
say "    (gang scheduling needs kind >= v0.32.0; you have: $(kind version))"

# Preflight: inotify limits. The Linux defaults (max_user_instances=128,
# max_user_watches=65536) are kind's best-documented bootstrap killer for a
# multi-node cluster: every node's kubelet/etcd/apiserver shares root's
# budget, something hits "too many open files", and kubeadm times out with
# connection refused on 6443. Raise to the values the kind docs recommend.
inst=$(sysctl -n fs.inotify.max_user_instances 2>/dev/null || echo 0)
wat=$(sysctl -n fs.inotify.max_user_watches 2>/dev/null || echo 0)
if [ "$inst" -lt 512 ] || [ "$wat" -lt 524288 ]; then
    say "inotify limits too low for kind (instances=$inst watches=$wat); raising to 512/524288"
    SUDO=""; [ "$(id -u)" = 0 ] || SUDO="sudo"
    $SUDO sysctl -w fs.inotify.max_user_instances=512 fs.inotify.max_user_watches=524288 || {
        say "FAIL: could not raise inotify limits; run as root:"
        say "  sysctl -w fs.inotify.max_user_instances=512 fs.inotify.max_user_watches=524288"
        exit 1
    }
fi

if ! kind get clusters 2>/dev/null | grep -qx "$CLUSTER"; then
    # --retain keeps the node containers on failure, so the REAL error (the
    # apiserver/etcd's own log, not kubeadm's connection-refused spam) can be
    # exported into logs/ and read after the fact.
    if ! kind create cluster --name "$CLUSTER" --image "$NODE_IMAGE" \
             --config "$FLUENCE/deploy/kind-config.yaml" --retain; then
        crash="logs/kind-crash-$(date +%Y%m%d-%H%M%S)"
        say "kind bootstrap FAILED; exporting node logs to $crash"
        kind export logs "$crash" --name "$CLUSTER" || true
        kind delete cluster --name "$CLUSTER" || true
        say "FAIL: see $crash (apiserver: */containers/kube-apiserver*.log, kubelet: */kubelet.log)"
        exit 1
    fi
fi
kubectl config use-context "kind-$CLUSTER" >/dev/null

say "=== 2. images, built from $FLUENCE and loaded into kind ==="
# Makefile 'image' target: docker build at the repo root (FROM the ghcr
# fluence-base, pulled automatically). Makefile 'python' target: the sidecar.
docker build -t "$IMG" "$FLUENCE"
docker build -t "$SIDECAR_IMG" -f "$FLUENCE/python/Dockerfile" "$FLUENCE/python"
kind load docker-image --name "$CLUSTER" "$IMG" "$SIDECAR_IMG"

say "=== 3. fluence (deploy/fluence-test.yaml: local image, pull Never) ==="
kubectl apply -f "$FLUENCE/deploy/fluence-test.yaml"
kubectl -n "$NS" rollout status deployment/fluence --timeout=180s

say "=== 4. qpu add-on: resources ConfigMap + device plugin (as the quantum e2e does) ==="
kubectl apply -f "$FLUENCE/deploy/fluence-resources-test.yaml"
# same belt-and-braces pull policy the e2e setup applies to the DaemonSet
kubectl -n "$NS" patch daemonset/fluence-deviceplugin --type=json \
    -p '[{"op":"replace","path":"/spec/template/spec/containers/0/imagePullPolicy","value":"IfNotPresent"}]' \
    2>/dev/null || true
# (a) overwrite the ConfigMap with the mock backend (deterministic selection,
# vendor/qrmi_type mock routes the sidecar to fluence.providers.mock)
kubectl apply -f manifests/resources-mock.yaml

say "=== 5. webhook: resources mount (delta b) + the real sidecar image (delta c) ==="
# (b) deploy/fluence-test.yaml gives the webhook no FLUENCE_RESOURCES and no
# ConfigMap mount, so it would inject FLUXION_BACKEND only (cmd/webhook/main.go)
# and the sidecar could not route to the mock provider. Mount it the way
# deploy/fluence.yaml does.
kubectl -n "$NS" patch deployment fluence-webhook --type=strategic -p '{
  "spec": {"template": {"spec": {
    "containers": [{"name": "webhook",
      "env": [{"name": "FLUENCE_RESOURCES", "value": "/etc/fluence/resources.yaml"}],
      "volumeMounts": [{"name": "config", "mountPath": "/etc/fluence"}]}],
    "volumes": [{"name": "config", "projected": {"sources":
      [{"configMap": {"name": "fluence-resources", "optional": true}}]}}]
  }}}}'
# (c) the real sidecar, never pulled over the kind-loaded build
kubectl -n "$NS" set env deployment/fluence-webhook \
    FLUENCE_SIDECAR_IMAGE="$SIDECAR_IMG" FLUENCE_SIDECAR_PULL_POLICY=Never

say "=== 6. restart so everything re-reads the (mock) resources config ==="
for d in deployment/fluence deployment/fluence-webhook daemonset/fluence-deviceplugin; do
    kubectl -n "$NS" rollout restart "$d"
    kubectl -n "$NS" rollout status "$d" --timeout=180s
done

say "=== 7. GATE: a node advertises fluxion.flux-framework.org/qpu ==="
# copied from test/e2e/quantum/setup.sh: don't race the kubelet's device
# registration
ok=0
for i in $(seq 1 60); do
    if kubectl get nodes -o jsonpath='{.items[*].status.allocatable}' 2>/dev/null \
         | grep -q 'fluxion.flux-framework.org/qpu'; then
        ok=1; break
    fi
    sleep 3
done
[ "$ok" = 1 ] || { say "FAIL: no node advertises the qpu resource (device plugin not registering)"; exit 1; }
say "qpu advertised"

say "=== 8. GATE: placement smoke, one small coscheduled gang ==="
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
if [ "$ok" != 1 ]; then
    say "--- smoke pods:"
    kubectl get pods -l fb-trial-id=fb-smoke-t0-c -o wide || true
    kubectl get events --sort-by=.lastTimestamp 2>/dev/null | tail -15 || true
    say "--- webhook log tail:"
    kubectl -n "$NS" logs deployment/fluence-webhook --tail=20 || true
fi
# clean up: pods + configmap, then the PodGroups the webhook created (README:
# clear the finalizer, then delete)
kubectl delete pods,configmap -l fb-trial-id=fb-smoke-t0-c --wait=true --timeout=120s >/dev/null 2>&1 || true
for g in fb-smoke-t0-c fb-smoke-t0-c-scout; do
    kubectl patch podgroup "$g" --type=merge -p '{"metadata":{"finalizers":null}}' >/dev/null 2>&1 || true
    kubectl delete podgroup "$g" --wait=false >/dev/null 2>&1 || true
done
[ "$ok" = 1 ] || { say "FAIL: the smoke gang did not complete; see the diagnostics above"; exit 1; }
say "PASS: the scout's sidecar fabricated a mock task, the workers ungated and completed"
say "setup done; now: bash run.sh"
