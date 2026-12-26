#!/usr/bin/env bash
# Install or upgrade the `campaigns` Helm release (helm upgrade --install makes the first install
# and every upgrade). Called by Jenkins after "Package chart". The agent needs helm and kubectl and
# the environment's kubeconfig (Jenkins binds it as KUBECONFIG). The chart generates the admin and
# JWT Secrets once and keeps them across upgrades; the other Secrets are created by hand once
# (docs/operations/deploy.md).
set -euo pipefail

: "${KUBECONFIG:?KUBECONFIG is required}"
: "${CAMPAIGNS_NAMESPACE:?CAMPAIGNS_NAMESPACE is required}"
: "${IMMUTABLE_TAG:?IMMUTABLE_TAG is required}"

DEPLOY_ENV="${DEPLOY_ENV:-dev}"
RELEASE="${CAMPAIGNS_RELEASE:-campaigns}"
CHART_TGZ="built-chart/oan-campaigns-service-${IMMUTABLE_TAG}.tgz"
VALUES="helm/environments/${DEPLOY_ENV}/oan-campaigns-service.yaml"
NS="${CAMPAIGNS_NAMESPACE}"

test -f "${CHART_TGZ}" || { echo "${CHART_TGZ} is missing: run ci/package_chart.py package (or promote) first" >&2; exit 1; }
echo "=== Deploying ${RELEASE} ${IMMUTABLE_TAG} to ${DEPLOY_ENV}, namespace ${NS} ==="

# The database root password the create-site job uses, copied from the frappe-common release
# (the shared PostgreSQL of the OAN clusters). Skipped when that namespace does not exist.
if kubectl -n frappe-common get secret oan-frappe-common-db >/dev/null 2>&1; then
  kubectl -n "${NS}" create secret generic oan-frappe-common-db \
    --from-literal=password="$(kubectl -n frappe-common get secret oan-frappe-common-db -o jsonpath='{.data.password}' | base64 -d)" \
    --dry-run=client -o yaml | kubectl apply -f -
fi

# Roll back by hand (not --atomic) so the failed pods' logs can be collected first. Only once a revision
# has deployed: before that, a failed install would be uninstalled with its volume (the site's files).
DEPLOYED="$(helm -n "${NS}" history "${RELEASE}" -o json 2>/dev/null \
  | python3 -c 'import json, sys; r = [x["revision"] for x in json.load(sys.stdin) if x["status"] == "deployed"]; print(r[-1] if r else "")' \
  2>/dev/null || true)"
if ! helm upgrade --install "${RELEASE}" "${CHART_TGZ}" --namespace "${NS}" -f "${VALUES}" \
  --set frappe.image.tag="${IMMUTABLE_TAG}" \
  --wait --wait-for-jobs --timeout 30m; then
  echo "=== helm upgrade failed ==="
  helm -n "${NS}" history "${RELEASE}" --max 3 || true
  kubectl -n "${NS}" get jobs,pods || true
  kubectl -n "${NS}" get events --field-selector type=Warning --sort-by=.lastTimestamp --no-headers \
    -o custom-columns=TIME:.lastTimestamp,REASON:.reason,OBJECT:.involvedObject.name,MESSAGE:.message \
    | grep -v FailedGetResourceMetric | tail -20 || true
  for pod in $(kubectl -n "${NS}" get pods -o json | python3 -c '
import json, sys
for p in json.load(sys.stdin).get("items", []):
    phase = p.get("status", {}).get("phase", "")
    statuses = p.get("status", {}).get("initContainerStatuses", []) + p.get("status", {}).get("containerStatuses", [])
    unhealthy = phase not in ("Running", "Succeeded") or any(
        not s.get("ready", False) and s.get("state", {}).get("terminated", {}).get("reason") != "Completed"
        for s in statuses
    )
    if unhealthy:
        print(p["metadata"]["name"])
'); do
    echo "=== logs of ${pod} ==="
    kubectl -n "${NS}" logs "${pod}" --all-containers --tail=40 || true
    kubectl -n "${NS}" logs "${pod}" --all-containers --previous --tail=40 2>/dev/null || true
  done
  if [ -n "${DEPLOYED}" ]; then
    echo "=== rolling back to revision ${DEPLOYED} ==="
    helm -n "${NS}" rollback "${RELEASE}" "${DEPLOYED}" --wait --timeout 10m || true
  fi
  exit 1
fi

helm -n "${NS}" status "${RELEASE}"
kubectl -n "${NS}" get pods
echo "=== ${DEPLOY_ENV} deploy complete: ${RELEASE} ${IMMUTABLE_TAG} ==="
