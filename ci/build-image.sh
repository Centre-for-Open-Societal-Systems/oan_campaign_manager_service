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
COMMIT="$(git rev-parse HEAD)"

umask 077
APPS_JSON="$(mktemp)"
trap 'rm -f "${APPS_JSON}"' EXIT
python3 -c 'import json, os, sys; json.dump([{"url": os.environ["AUTH_REPO"], "branch": os.environ["AUTH_BRANCH"]}, {"url": os.environ["CONNECTOR_REPO"], "branch": os.environ["CONNECTOR_BRANCH"]}, {"url": os.environ["CAMPAIGNS_REPO"], "branch": os.environ["BRANCH_NAME"]}], open(sys.argv[1], "w"))' "${APPS_JSON}"

# Pinned: the Dec 14 realtime refactor adds check-backend.js and new nginx files that the
# layered Containerfile COPYs with the clone's modes. Bump deliberately, after a test build.
FRAPPE_DOCKER_REF="${FRAPPE_DOCKER_REF:-075f5b7ece8e4d529f620c42b566a658f3dd4b50}"
rm -rf frappe_docker
git init -q frappe_docker
git -C frappe_docker fetch -q --depth 1 https://github.com/frappe/frappe_docker.git "${FRAPPE_DOCKER_REF}"
git -C frappe_docker checkout -q FETCH_HEAD
# The umask above makes the clone 0600; the image runs as a non-root user and COPY keeps the modes.
chmod -R u=rwX,go=rX frappe_docker
( cd frappe_docker && DOCKER_BUILDKIT=1 docker buildx build \
    --build-arg FRAPPE_PATH="${FRAPPE_PATH}" \
    --build-arg FRAPPE_BRANCH="${FRAPPE_BRANCH}" \
    --secret id=apps_json,src="${APPS_JSON}" \
    --label org.opencontainers.image.revision="${COMMIT}" \
    --tag "${IMAGE_URI}:${IMMUTABLE_TAG}" \
    --tag "${IMAGE_URI}:${BRANCH_NAME}-latest" \
    --file images/layered/Containerfile \
    --load . )

aws ecr get-login-password --region "${AWS_REGION}" | docker login --username AWS --password-stdin "${REGISTRY}"
aws ecr describe-repositories --region "${AWS_REGION}" --repository-names "${ECR_REPO}" >/dev/null 2>&1 \
  || aws ecr create-repository --region "${AWS_REGION}" --repository-name "${ECR_REPO}" >/dev/null
docker push "${IMAGE_URI}:${IMMUTABLE_TAG}"
docker push "${IMAGE_URI}:${BRANCH_NAME}-latest"
# Scoped clean-up only; never prune a shared agent.
docker rmi "${IMAGE_URI}:${IMMUTABLE_TAG}" "${IMAGE_URI}:${BRANCH_NAME}-latest" || true
