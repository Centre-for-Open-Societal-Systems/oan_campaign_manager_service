#!/usr/bin/env bash
# Package helm/oan-campaigns-service and apisix/k8s for this build: chart version and appVersion = the image tag,
# into built-chart/. The frappe-service dependency is vendored in the chart's charts/ folder.
set -euo pipefail
: "${IMMUTABLE_TAG:?IMMUTABLE_TAG is required}"
rm -rf built-chart built-gateway-chart
helm lint helm/oan-campaigns-service -f "helm/environments/${DEPLOY_ENV:-dev}/oan-campaigns-service.yaml" --set frappe.image.tag="${IMMUTABLE_TAG}"

# The charts are annotated and pinned to this build's image, so oan-helm can list them (ci/package_chart.py).
AWS_ACCOUNT_ID="$(aws sts get-caller-identity --query Account --output text)"
export IMAGE_TAG="${IMMUTABLE_TAG}"
export IMAGE_REPOSITORY="${AWS_ACCOUNT_ID}.dkr.ecr.${AWS_REGION:?AWS_REGION is required}.amazonaws.com/${ECR_REPO:?ECR_REPO is required}"
export SOURCE_COMMIT="$(git rev-parse --verify HEAD)"
export COMMIT_SUBJECT="$(git log -1 --pretty=%s)"
python3 ci/package_chart.py package
python3 ci/package_chart.py gateway-package
ls built-chart built-gateway-chart
