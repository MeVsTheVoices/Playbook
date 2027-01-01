# Internal SearXNG

This standalone overlay deploys an internal SearXNG service with an example
client policy for the n8n Assistant. The `ClusterIP` Service has no ingress or
host port, and the NetworkPolicy allows only matching n8n application pods.
Verify that your cluster enforces NetworkPolicy before relying on this
restriction, and update the selectors for a differently named installation.
The service allows JSON results without a client API key.
SearXNG still sends search terms to upstream engines, which can rate-limit
requests, so never send credentials or private workflow data in search terms.
This does not provision an Assistant model or a code sandbox.

## Deploy

From the repository root, create the namespace and a SearXNG server secret.
The command generates the secret in memory and sends it directly to Kubernetes:

```sh
kubectl apply -f deployments/searxng/namespace.yaml
(
  set -o pipefail
  openssl rand -hex 32 | tr -d '\n' |
    kubectl create secret generic searxng -n searxng --from-file=secret-key=/dev/stdin
)
```

Skip Secret creation if it already exists. Do not change the key on a routine
redeploy or store it in Git. Render and inspect before applying; the local
render tests use Python 3 with PyYAML:

```sh
kubectl kustomize deployments/searxng
python3 deployments/searxng/test_render.py
kubectl apply -k deployments/searxng
kubectl rollout status -n searxng deployment/searxng --timeout=5m
```

Follow the [n8n Assistant web search setup](../n8n/README.md#optional-assistant-web-search).
Verify a harmless search from the n8n pod (the test fails for empty results):

```sh
kubectl exec -n n8n deployment/n8n -- node --input-type=module -e '
  const url = new URL("/search", process.env.N8N_INSTANCE_AI_SEARXNG_URL);
  url.search = new URLSearchParams({ q: "n8n documentation", format: "json" });
  const response = await fetch(url, { signal: AbortSignal.timeout(20000) });
  if (!response.ok) throw new Error(`Search returned HTTP ${response.status}`);
  const { results } = await response.json();
  if (!results?.length) throw new Error("Search returned no results");
  console.log(`${results.length} results`);
'
```

In n8n, confirm that **Settings > Assistant > Web search** shows server
configuration. Ask the Assistant to find an n8n documentation page and link it.
