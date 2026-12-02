# rrotor with Helm

One rrotor per release: a StatefulSet of **one** replica with its own volume for `/data`, a Service, an Ingress at
your public host, and a Secret for the runtime's token when you give one. It is one box, and the chart refuses more
replicas, unless you make it a [cluster](#a-cluster): `replicas` nodes of the one runtime behind the same Service and
Ingress. There is no autoscaling. For a second rrotor, install a second release. The chart is
`deploy/helm/rrotor/`.

## What the cluster must allow

The sandbox inside rrotor needs seccomp and AppArmor unconfined and an unmasked `/proc`
([README](README.md#the-containers-privileges-and-why)). On Kubernetes an unmasked `/proc` is allowed only for a
pod in its own user namespace, so the pod sets:

```yaml
hostUsers: false                 # a user namespace for the pod: uid 0 inside is not root on the node
securityContext:                 # the container's
  seccompProfile: {type: Unconfined}
  appArmorProfile: {type: Unconfined}
  procMount: Unmasked
  readOnlyRootFilesystem: true
  allowPrivilegeEscalation: false
  capabilities: {drop: ["ALL"]}
```

That asks of the cluster:

- **Kubernetes 1.33 or later**, where user namespaces (`UserNamespacesSupport`) and `ProcMountType` are on by
  default. On 1.30 to 1.32 both feature gates must be turned on, on the API server and every kubelet.
- **Nodes that support user namespaces for pods:** Linux 6.3 or later with idmapped mounts on the volume's
  filesystem, and a runtime that supports them (containerd 2.0 or later, or CRI-O 1.25 or later).
- **Admission that allows it:** Pod Security Admission's `baseline` and `restricted` levels refuse an unconfined
  seccomp or AppArmor profile and an unmasked `/proc`, so the namespace needs the `privileged` level:

```sh
kubectl create namespace rrotor
kubectl label namespace rrotor pod-security.kubernetes.io/enforce=privileged
```

  A policy engine (Kyverno, Gatekeeper) needs the same exception for this namespace.
- **On Ubuntu 23.10 or later nodes:** `kernel.apparmor_restrict_unprivileged_userns=0` on the node (not a
  namespaced sysctl: set it in the node image or its bootstrap).

**What refuses it:** GKE Autopilot (it does not allow unconfined seccomp or AppArmor, or `procMount`), and any
cluster whose admission enforces `baseline` or `restricted` on the namespace. On GKE use a Standard cluster; on EKS
and AKS, node groups that meet the points above. If the pod is admitted but the sandbox still cannot start,
`GET /v1/health` says which layer and why, and rrotor refuses runs rather than run them unsandboxed.

## Install

Make a runtime key for each caller (`openssl rand -hex 32`) and take its SHA-256
(`printf %s "$KEY" | sha256sum`), then:

```sh
helm install rrotor deploy/helm/rrotor -n rrotor \
  --set publicHost=rrotor.acme.com \
  --set 'runtime.keysSha256={<SHA-256 of a runtime key>}' \
  --set ingress.className=nginx \
  --set ingress.certManagerClusterIssuer=letsencrypt
```

The notes print the connector, `https://rrotor.acme.com/mcp`. Point the host's DNS at the Ingress's address. No
licence key, no account and no server are needed.

**With your own server** ([README](README.md#with-your-own-server)), add `--set server=https://<your server>` and
the runtime's id and token there (`runtime.id`, `runtime.token`, together). To keep the token out of Helm's values,
make the Secret yourself and name it:

```sh
kubectl -n rrotor create secret generic rrotor-runtime \
  --from-literal=RROTOR_RUNTIME_ID=<runtime id> --from-literal=RROTOR_RUNTIME_TOKEN=<runtime token>
helm install rrotor deploy/helm/rrotor -n rrotor --set publicHost=rrotor.acme.com \
  --set server=https://<your server> --set existingSecret=rrotor-runtime
```

## Values

| Value | Default | What |
|---|---|---|
| `publicHost` | (required) | The exact host rrotor answers at |
| `runtime.keysSha256` | `[]` | The SHA-256 of each runtime key that may call it (`RROTOR_KEYS_SHA256`); with a server and its link, the keys come down the link |
| `server` | | Your own server (`RROTOR_SERVER`). Empty: no server, no link, and rrotor calls nobody |
| `runtime.id`, `runtime.token` | | Only with a server: the runtime's id and token there, optional, given together, into the chart's Secret (unless `existingSecret` is set) |
| `existingSecret` | | A Secret of yours that may hold `RROTOR_RUNTIME_ID`, `RROTOR_RUNTIME_TOKEN` and `OTEL_EXPORTER_OTLP_HEADERS`; each is read only if it is there |
| `link` | `on` | With a server: `off` for no link to it (`RROTOR_LINK`) |
| `image.repository`, `image.tag` | `ghcr.io/glyphh-ai/rrotor`, the chart's `appVersion` | The image |
| `pullSecrets` | `[]` | Image pull secrets, for a mirror |
| `size` | `small` | `small`: 1 CPU (shared: 250m requested), 1 GiB, 3 GiB disk; `medium`: 2 CPU, 4 GiB, 10 GiB; `large`: 2 CPU, 8 GiB, 20 GiB |
| `resources` | | Requests and limits, replacing the preset's |
| `persistence.storageClass`, `persistence.size` | the default class, the preset's size | The volume for `/data` (`ReadWriteOnce`) |
| `ingress.enabled`, `ingress.className` | `true`, | The Ingress |
| `ingress.certManagerClusterIssuer` | | Adds `cert-manager.io/cluster-issuer`, so cert-manager issues the certificate |
| `ingress.tls.enabled`, `ingress.tls.secretName` | `true`, `<release>-rrotor-tls` | The certificate's Secret |
| `ingress.annotations` | | More annotations, for your controller |
| `podDisruptionBudget.enabled` | `false` | One replica: `minAvailable: 1`, a node drain then waits until you move rrotor by hand. A cluster always has `maxUnavailable: 1` |
| `cluster.enabled`, `replicas` | `false`, 3 | A cluster of `replicas` nodes ([below](#a-cluster)); without it, one replica |
| `cluster.ha` | `false` | `RROTOR_CLUSTER_HA`: `true`, the cluster elects its head by a majority of voters; `false`, the head is moved by hand (`rrotord cluster promote`) |
| `cluster.secret`, `cluster.secretPrevious` | made on install | `RROTOR_CLUSTER_SECRET` (and `_PREVIOUS` while one rolls out), into the Secret `<release>-rrotor-cluster` |
| `cluster.existingSecret` | | A Secret of yours with `RROTOR_CLUSTER_SECRET` (and optionally `RROTOR_CLUSTER_SECRET_PREVIOUS`) |
| `cluster.head` | `<release>-rrotor-0` | `RROTOR_CLUSTER_HEAD`: the pod that makes the cluster the first time |
| `cluster.evictAfter`, `cluster.logKeep` | rrotor's, `24h` and `1g` | `RROTOR_CLUSTER_EVICT_AFTER`, `RROTOR_CLUSTER_LOG_KEEP` |
| `cluster.port`, `cluster.clusterDomain` | `7778`, `cluster.local` | The cluster's port, and Kubernetes' DNS domain for the headless Service's name |
| `cluster.networkPolicy.enabled`, `cluster.antiAffinity` | `true`, `true` | The NetworkPolicy; the spread across machines and zones (not with `affinity` set) |
| `nodeSelector`, `tolerations`, `affinity` | | Where it runs: e.g. a node group that meets the requirements above |
| `drain.endpoint` | | Your OpenTelemetry collector, OTLP over HTTP (`OTEL_EXPORTER_OTLP_ENDPOINT`), e.g. `http://otel-collector.observability:4318`; empty: no drain |
| `drain.headers` | | `OTEL_EXPORTER_OTLP_HEADERS` (an API key), into the Secret; or that key in `existingSecret` |
| `drain.resourceAttributes`, `drain.serviceName` | | `OTEL_RESOURCE_ATTRIBUTES`, `OTEL_SERVICE_NAME` |
| `drain.tracesSampler`, `drain.tracesSamplerArg` | | `OTEL_TRACES_SAMPLER`, `OTEL_TRACES_SAMPLER_ARG` (other `OTEL_*` variables, such as a CA certificate, in `extraEnv`) |
| `drain.signals`, `drain.buffer` | `logs,metrics,traces,audit`, `10000` | `RROTOR_DRAIN_SIGNALS`, `RROTOR_DRAIN_BUFFER` |
| `drain.at` | `head` | `RROTOR_DRAIN_AT`: in a cluster, `head` sends every pod's signals by the head (one egress, from the head's pod); `node`, each pod exports itself |
| `drain.payloads` | `off` | `RROTOR_LOG_PAYLOADS`: inputs and results in your drain |
| `serverLogs` | `off` | `RROTOR_SERVER_LOGS`: the same signals to your server too; the chart refuses it without `server`, or with `link: "off"` |
| `agentSessions` | `off` | `RROTOR_AGENT_SESSIONS`: `on`, a caller may open a session with an agent CLI itself (`agent_start`, `POST /v1/clis/{name}/agent`); `off`, an agent is run by a program (`ctx.agent`) only |
| `audit.retentionDays`, `audit.maxMb` | `90`, `1024` | The audit log on the volume ([Logs, audit and drains](README.md#logs-audit-and-drains)) |
| `extraEnv` | | More environment, e.g. `RROTOR_LOG_LEVEL` |

The probes check `/healthz` (startup, liveness) and `/readyz` (readiness: 200 while the pod may take traffic) and
can be changed. The Ingress must
pass the `Host` header through (every common controller does) and keep a stream open: for ingress-nginx,
`nginx.ingress.kubernetes.io/proxy-read-timeout: "3600"` keeps long MCP streams from being cut.

Without an Ingress (`ingress.enabled=false`), put your own load balancer in front of the Service on port 80: it
must end TLS for the public host and pass `Host` through.

## A cluster

Several nodes of one runtime ([README, A cluster](README.md#a-cluster)), of any number, with no key:

```sh
helm install rrotor deploy/helm/rrotor -n rrotor --set publicHost=rrotor.acme.com \
  --set 'runtime.keysSha256={<SHA-256 of a runtime key>}' \
  --set cluster.enabled=true --set replicas=3 --set cluster.ha=true
```

- **The head:** with `cluster.ha=true` the pods elect it, and another voter takes over when it is lost; with
  `false`, the default, it stays `rrotor-0` until you move it (`rrotord cluster promote`,
  [README](README.md#manual-failover-rrotor_cluster_haoff)).

- **The pods** `rrotor-0..2` start together (`podManagementPolicy: Parallel`), each with its own claim
  (`data-rrotor-<n>`), spread across machines and zones where the scheduler can. `RROTOR_NODE_ID` is the pod's
  name; the nodes find each other at the headless Service (`RROTOR_CLUSTER_DNS`), which carries port 7778 and lists
  pods before they are ready. `rrotor-0` makes the cluster and is its head.
- **Traffic:** the Service and the Ingress reach the ready pods only: `/readyz` keeps a pod joining, catching up or
  refused out.
- **The secret** is made on install and kept across upgrades (`lookup`), and kept when the release is uninstalled;
  or bring your own in `cluster.existingSecret`. To roll it: the new one in `cluster.secret`, the old in
  `cluster.secretPrevious`, upgrade, then drop the old.
- **The NetworkPolicy** lets 7778 in from the release's own pods only, and the API's port from anywhere (your
  Ingress controller); it needs a CNI that enforces policy.
- **Commands:** `kubectl -n rrotor exec rrotor-0 -- rrotord cluster leave rrotor-2`. To shrink, leave the highest
  pods first, then lower `replicas`; their claims stay until you delete them.
- `replicas` defaults to 3 with the cluster on; `replicas` above 1 without it is refused. A cluster of one
  (`replicas=1`) is allowed, to grow later.

## Air-gapped

rrotor itself needs nothing from outside: with no `server` it has no link and calls nobody, so the default install
is the air-gapped one. Mirror the image into your registry (`image.repository`, `image.tag`, `pullSecrets`) and give
the runtime keys' hashes (`runtime.keysSha256`). The certificate comes from your own issuer or a TLS Secret you make
(`ingress.tls.secretName`).

## Upgrade, back up, remove

- **Upgrade:** `helm upgrade rrotor deploy/helm/rrotor -n rrotor --reuse-values --set image.tag=<version>`. The one
  pod is replaced; the volume stays. In a cluster the pods are replaced one at a time, the highest first.
- **From chart 0.1:** chart 0.2 starts pods in parallel, a StatefulSet field Kubernetes does not let change in
  place. Once, before the upgrade: `kubectl -n rrotor delete statefulset rrotor --cascade=orphan` (the pod and its
  volume stay; the upgrade adopts them).
- **Back up:** a VolumeSnapshot of the claim `data-rrotor-0`, or stop the pod
  (`kubectl -n rrotor scale statefulset/rrotor --replicas=0`, the one time you scale it) and copy the volume
  ([README, Backups](README.md#backups)), then `--replicas=1` again.
- **Remove:** `helm uninstall rrotor -n rrotor` keeps the claim, and so `/data`; delete `data-rrotor-0` to remove
  it.
