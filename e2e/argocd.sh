#!/bin/sh
# Starts a kind cluster with ArgoCD and one application, and writes the URL
# and a token for the bot to e2e/.env.
#
#   ./e2e/argocd.sh        create
#   ./e2e/argocd.sh down   delete
#
# The cluster gets its own kubeconfig (e2e/.kubeconfig), so your current
# kubectl context is not changed.
set -eu
cd "$(dirname "$0")"
export KUBECONFIG="$PWD/.kubeconfig"
url=https://localhost:30443

if [ "${1:-up}" = down ]; then
  kind delete cluster --name slackbot
  rm -f .kubeconfig .env
  exit 0
fi

kind get clusters | grep -qx slackbot || kind create cluster --name slackbot --config kind.yaml
helm upgrade --install argocd argo-cd --repo https://argoproj.github.io/argo-helm \
  --version 10.20.4 -n argocd --create-namespace -f argocd-values.yaml --wait --timeout 10m
kubectl apply -f guestbook.yaml

api() { curl -sk --retry 10 --retry-all-errors -H 'Content-Type: application/json' "$@"; }
token() { sed -n 's/.*"token":"\([^"]*\)".*/\1/p'; }

password=$(kubectl -n argocd get secret argocd-initial-admin-secret -o jsonpath='{.data.password}' | base64 -d)
admin=$(api "$url/api/v1/session" -d "{\"username\":\"admin\",\"password\":\"$password\"}" | token)
bot=$(api "$url/api/v1/account/slackbot/token" -H "Authorization: Bearer $admin" -d '{}' | token)
[ -n "$bot" ] || { echo "could not create a token for the slackbot account" >&2; exit 1; }

printf 'ARGOCD_URL=%s\nARGOCD_TOKEN=%s\n' "$url" "$bot" > .env
echo "ArgoCD is at $url (user admin, password $password)"
echo "URL and bot token are in e2e/.env"
