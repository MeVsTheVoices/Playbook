#!/bin/bash
set -euo pipefail

repo=MeVsTheVoices/servarr-deployment
namespace=servarr
runner=servarr-cluster-arm64
directory="$(cd "$(dirname "$0")" && pwd)"

existing="$(gh api "repos/$repo/actions/runners" --paginate \
  --jq "[.runners[] | select(.name == \"$runner\")] | length")"
if [ "$existing" -eq 0 ]; then
  if [ -n "$(kubectl -n "$namespace" get secret servarr-runner-registration --ignore-not-found -o name)" ]; then
    echo "Registration Secret already exists; inspect it before proceeding." >&2
    exit 1
  fi
  gh api -X POST "repos/$repo/actions/runners/registration-token" --jq .token |
    kubectl -n "$namespace" create secret generic servarr-runner-registration --from-file=token=/dev/stdin
  trap 'kubectl -n "$namespace" delete secret servarr-runner-registration --ignore-not-found' EXIT
fi

kubectl apply -k "$directory"
kubectl -n "$namespace" rollout status deployment/servarr-actions-runner --timeout=6m
for attempt in {1..60}; do
  status="$(gh api "repos/$repo/actions/runners" --paginate \
    --jq ".runners[] | select(.name == \"$runner\") | .status")"
  if [ "$status" = online ] &&
    kubectl -n "$namespace" logs deployment/servarr-actions-runner | grep -i 'listening for jobs' >/dev/null; then
    echo "Repository runner is online."
    exit 0
  fi
  sleep 5
done
echo "Runner did not register or come online; inspect its pod before retrying." >&2
exit 1
