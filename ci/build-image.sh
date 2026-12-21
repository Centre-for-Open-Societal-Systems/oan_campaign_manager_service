#!/usr/bin/env bash
# Build the Frappe v16 container image (with oan_auth_service, oan_messaging_service, and
# oan_campaigns) and push it to ECR.
set -euo pipefail

: "${AWS_REGION:?AWS_REGION is required}"
: "${ECR_REPO:?ECR_REPO is required}"
: "${FRAPPE_PATH:?FRAPPE_PATH is required}"
: "${FRAPPE_BRANCH:?FRAPPE_BRANCH is required}"
: "${AUTH_REPO:?AUTH_REPO is required}"
: "${AUTH_BRANCH:?AUTH_BRANCH is required}"
: "${CONNECTOR_REPO:?CONNECTOR_REPO is required}"
: "${CONNECTOR_BRANCH:?CONNECTOR_BRANCH is required}"
: "${CAMPAIGNS_REPO:?CAMPAIGNS_REPO is required}"
: "${BRANCH_NAME:?BRANCH_NAME is required}"
: "${IMMUTABLE_TAG:?IMMUTABLE_TAG is required}"

AWS_ACCOUNT_ID="$(aws sts get-caller-identity --query Account --output text)"
case "${AWS_ACCOUNT_ID}" in *[!0-9]*|'') exit 1 ;; esac
test "${#AWS_ACCOUNT_ID}" = 12
REGISTRY="${AWS_ACCOUNT_ID}.dkr.ecr.${AWS_REGION}.amazonaws.com"
IMAGE_URI="${REGISTRY}/${ECR_REPO}"

umask 077
APPS_JSON="$(mktemp)"
trap 'rm -f "${APPS_JSON}"' EXIT
python3 -c 'import json, os, sys; json.dump([{"url": os.environ["AUTH_REPO"], "branch": os.environ["AUTH_BRANCH"]}, {"url": os.environ["CONNECTOR_REPO"], "branch": os.environ["CONNECTOR_BRANCH"]}, {"url": os.environ["CAMPAIGNS_REPO"], "branch": os.environ["BRANCH_NAME"]}], open(sys.argv[1], "w"))' "${APPS_JSON}"

# The image build lives in oan-service-helm (image/), shared by the OAN Frappe services. Bump the ref
# deliberately. It needs the frappe-service chart 8.0.91-oan.8 or later (webserver_host and webserver_port).
OAN_SERVICE_HELM_REF="${OAN_SERVICE_HELM_REF:-9d331ffc37a234237d267030cee2186fd97ee892}"
rm -rf oan-service-helm
git init -q oan-service-helm
git -C oan-service-helm fetch -q --depth 1 https://github.com/Centre-for-Open-Societal-Systems/oan-service-helm.git "${OAN_SERVICE_HELM_REF}"
git -C oan-service-helm checkout -q FETCH_HEAD
FRAPPE_PATH="${FRAPPE_PATH}" FRAPPE_BRANCH="${FRAPPE_BRANCH}" oan-service-helm/image/build.sh "${APPS_JSON}" \
  "${IMAGE_URI}:${IMMUTABLE_TAG}" "${IMAGE_URI}:${BRANCH_NAME}-latest"

aws ecr get-login-password --region "${AWS_REGION}" | docker login --username AWS --password-stdin "${REGISTRY}"
aws ecr describe-repositories --region "${AWS_REGION}" --repository-names "${ECR_REPO}" >/dev/null 2>&1 \
  || aws ecr create-repository --region "${AWS_REGION}" --repository-name "${ECR_REPO}" >/dev/null
docker push "${IMAGE_URI}:${IMMUTABLE_TAG}"
docker push "${IMAGE_URI}:${BRANCH_NAME}-latest"
# Scoped clean-up only; never prune a shared agent.
docker rmi "${IMAGE_URI}:${IMMUTABLE_TAG}" "${IMAGE_URI}:${BRANCH_NAME}-latest" || true
