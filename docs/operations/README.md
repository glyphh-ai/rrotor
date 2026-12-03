# Operations

[Docs](../README.md) › Operations

Running a rrotor of your own.

| Page | What |
|---|---|
| [Self-hosting](../self-hosting/README.md) | The guide: the three packages, the environment, a cluster, logs, the container's privileges, what it reaches, upgrades, backups |
| [Docker Compose](../self-hosting/compose.md), [Helm](../self-hosting/helm.md), [Terraform](../self-hosting/terraform.md) | Each package, step by step |
| [The cluster](cluster.md) | How several nodes are one runtime: the head, the log, failover, elected heads |
| [Pipelines](pipelines.md) | Running, watching, replaying and mending semantic pipelines: recovery after a crash, the size cap, cancelling, every refusal and its audit event, what a cluster promises |
| [Logs, audit and drains](observability.md) | Log lines, the OpenTelemetry drain, what is never logged |
| [Upgrades](../self-hosting/README.md#upgrades) | A new image tag; what a cluster does meanwhile |
| [Backups](../self-hosting/README.md#backups) | `/data` is the whole rrotor; what is in it is in [the data volume](../reference/data-volume.md) |
| [Configuration](../reference/configuration.md) | Every environment variable |
| [Hosted machines](hosted-machines.md) | The `hosted` and `doorman` modes: built, and off |

## Self-hosting in short

A self-hosted rrotor is the published image in `self` mode on its owner's machine, cluster or cloud, one rrotor per
volume, on HTTP `:7777` behind whatever ends TLS. It needs `RROTOR_PUBLIC_HOST`, the one exact host it answers at,
and nothing else: no licence key (one only adds Glyphh's own services, [the licence](../concepts/licence.md)), no registration and no server. Its callers use runtime keys
(`RROTOR_KEYS_SHA256`), and it is gated as [the API](../reference/rest-api.md) says. The packages (Docker Compose, the Helm chart, the
Terraform modules), the environment, the container's privileges, the outbound connections, backups and upgrades are
in [`self-hosting/`](../self-hosting/README.md). A setting missing or malformed stops it at start with `E_CONFIG`,
naming the variable.

- **With a server of its owner's** (`RROTOR_SERVER`, and `RROTOR_LINK` not `off`): it links out as
  `hello {mode: self}` with the runtime's id and token there, `RROTOR_RUNTIME_ID` (a UUID) and
  `RROTOR_RUNTIME_TOKEN`. They are optional and given together (one without the other is `E_CONFIG`), and they
  matter only with a server: they are the link's credentials. With Glyphh's server, the runtime is registered on
  the platform (`POST /v1/runtimes/self`), which shows its id and token once.
- **With no server** there is no link: nothing is sent anywhere, no sign-in is checked, and
  `RROTOR_SERVER_LOGS=on` is `E_CONFIG`.
- **What the container lacks:** when bwrap cannot start, a self-hosted rrotor reads from `/proc` what is in its way
  (its seccomp mode, its AppArmor profile, mounts over `/proc`, the user-namespace sysctl) and puts it in the
  health as `sandbox.container_needs`, one sentence each with the fix. Runs are refused until it is fixed; the API
  is served.
- **Never paused:** a `pause` is ignored in `self` mode.
- **Several nodes as one runtime:** the cluster's membership, replication, manual failover, elected heads and its
  drain at the head are built ([the cluster](cluster.md)), and the packages run one.
