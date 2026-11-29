# RomM deployment

This independent overlay renders the [community RomM chart](https://github.com/HenriqZimer/romm-helm-chart)
1.5.5 with RomM 5.2.0; RomM does not publish an official Helm chart. It
uses Kustomize and Helm to render, then `kubectl apply` to manage the
resources; this does **not** create a Helm release. Do not mix deployment
methods without planning ownership and backing up data. Review release notes and the
upstream chart before upgrading: RomM 5.3+ requires a configured library layout.

On 2026-11-29, RomM, MariaDB and Valkey reached readiness on the inspected
cluster. HTTPS through the Tailscale operator and administrator login worked;
all six Longhorn claims bound. The library was empty; scans, game transfers,
WebSockets and tailnet authorization from other devices were not tested.

The overlay creates one RomM, MariaDB and Valkey instance in `romm`, with
ClusterIP services and a Tailscale operator ingress. It assumes the existing
`tailscale` IngressClass, operator namespace and proxy labels. The requested
hostname is `romm` and RomM's base URL assumes
the assigned `https://romm.<your-tailnet>.ts.net` hostname; configure this
in the separately managed `romm-site` ConfigMap. HTTPS terminates at the operator
proxy; proxy-to-app traffic is HTTP. No Funnel is configured. Review tailnet
grants, operator proxy tags and HTTPS certificate availability first. The
first visitor can create the administrator account, so restrict access and
complete setup immediately.

Ingress NetworkPolicies restrict the app to the operator proxy for this
ingress and the database services to the RomM pod. Valkey has **no password**;
do not rely on ClusterIP as a security boundary. Confirm the cluster enforces
NetworkPolicies and verify both permitted and denied traffic; policies are
additive, and node-originated traffic and administrative access are separate
considerations. The overlay does not restrict egress. Metadata scans and other
features can contact external services.

Six single-writer Longhorn claims request 42Gi total: 32Gi library, 4Gi
database, 2Gi each for resources and assets, and 1Gi each for config and
Valkey. With two Longhorn replicas this can require roughly 84Gi of replica
capacity. Check actual capacity, replica policy and backup plans. The library
starts **empty**; this does not mount an existing NAS or copy any ROMs. Size or
replace its claim before deploying to match your library and storage design.
Organize legally obtained files according to the
[RomM library layout](https://docs.romm.app/5.2.0/getting-started/folder-structure/).
Back up database, library, assets, resources, config and the authentication
secret together; do not prune or delete PVCs. The Valkey volume stores
background-task state; its snapshot configuration can lose recent tasks.
These single instances are not highly available. Chart-provided CPU and memory
requests and limits require node headroom; check scheduling and disk capacity.
RomM runs as UID/GID 1000 with fsGroup 1000; MariaDB runs as UID/GID 999
with fsGroup 999. Confirm the storage driver honors fsGroup. MariaDB is
scheduled on arm64 nodes: on the inspected NUC's 7.0.0-44 kernel, its `gosu`
and bootstrap processes hung. This is a cluster-specific constraint; recheck
node compatibility before changing it. The app waits for ready DB and Valkey
service endpoints before startup; check logs if it does not recover.

## Render and prepare

Requires Helm, kubectl with Helm-enabled Kustomize, Python 3 and Ruby (for the
offline render tests), plus access to the chart repository:

```sh
kubectl kustomize deployments/romm --enable-helm > deployments/romm/rendered.yaml
python3 -m unittest discover -s deployments/romm -p 'test_*.py' -v
```

The [GitHub Actions workflow](../../.github/workflows/romm.yml) runs these
render checks on changes and can be dispatched manually. It has no cluster
credentials and does not deploy; cluster changes remain a separate reviewed
operator action.

Inspect the entire rendered manifest, particularly images, storage, ingress
and policies. The chart cache and rendered output are ignored. Before any
apply, verify `kubectl config current-context` and the target cluster. After
approving namespace creation:

```sh
kubectl apply -f deployments/romm/namespace.yaml
```

Create the ConfigMap using the HTTPS hostname expected for this tailnet:

```sh
kubectl create configmap romm-site -n romm \
  --from-literal=base-url=https://romm.YOUR-TAILNET.ts.net
```

Verify the operator's assigned ingress hostname later. If it differs, update
the ConfigMap and restart the RomM deployment so it reads the new value.

Create `romm-credentials` separately using three protected files containing
no trailing newline. Generate a unique authentication key with
`openssl rand -hex 32` and separate strong random database and root passwords.
Keep the files outside the repository, restrict their permissions, and never
commit, print, or pass their contents as command arguments:

```sh
kubectl create secret generic romm-credentials -n romm \
  --from-file=auth-secret-key=PATH_TO_AUTH_KEY \
  --from-file=database-password=PATH_TO_DB_PASSWORD \
  --from-file=database-root-password=PATH_TO_DB_ROOT_PASSWORD \
  --dry-run=client -o yaml | kubectl apply -f -
```

The MariaDB password is used for both the application and database. MariaDB
initialization variables only apply to a new database; changing the Secret
alone does **not** rotate existing database credentials. Back up the auth key:
changing or losing it affects existing sessions and encrypted data. Add any
metadata provider credentials separately as Secret references after consulting
[RomM's provider documentation](https://docs.romm.app/5.2.0/getting-started/metadata-providers/);
at least one provider is recommended for useful scans.

## Review and deploy

```sh
if kubectl diff -f deployments/romm/rendered.yaml; then
  echo "No changes"
else
  status=$?
  [ "$status" -eq 1 ] || exit "$status"
fi
# Review the complete diff. For a fresh install, apply everything except
# the ingress while setting up the initial admin:
ruby -ryaml -rjson -e 'items=YAML.load_stream(File.read(ARGV[0])).compact.reject { |x| x["kind"] == "Ingress" }; puts JSON.generate({"apiVersion"=>"v1", "kind"=>"List", "items"=>items})' deployments/romm/rendered.yaml | kubectl apply -f -
kubectl rollout status -n romm deployment/romm --timeout=20m
# Create the initial admin through a trusted port-forward, or temporarily
# restrict tailnet grants to the intended administrator before applying the
# ingress and completing the setup wizard. Never expose a fresh wizard broadly.
# Once the admin account is secured, apply the complete reviewed manifest:
kubectl apply -f deployments/romm/rendered.yaml
kubectl rollout status -n romm deployment/romm-db --timeout=10m
kubectl rollout status -n romm deployment/romm-redis --timeout=10m
kubectl rollout status -n romm deployment/romm --timeout=20m
kubectl get pvc,pods,ingress -n romm
```

Confirm the assigned HTTPS hostname, access and setup from an authorized
tailnet device, denial from an unauthorized device and unrelated cluster pod,
and upload/download and scan behavior. Large transfers and WebSockets have not
been verified through this proxy. The TCP readiness probe only checks that the
port is listening. Inspect logs and actual functionality as well. If the
operator labels differ, adjust the policy before expecting access.

The initial deployment's administrator is `admin`; its generated password is
stored as `admin-password` in the `romm-credentials` Kubernetes Secret. A
trusted cluster administrator can retrieve it locally with
`kubectl get secret -n romm romm-credentials -o go-template='{{index .data "admin-password" | base64decode}}'`.
Change it in RomM and remove the bootstrap key from the Secret after safely
recording the new password. Do not put either password into GitHub Actions.
