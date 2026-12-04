# rrotor with Docker Compose

One Linux machine runs rrotor and [Caddy](https://caddyserver.com) in front of it; Caddy obtains and renews the
HTTPS certificate for your public host by itself. The files are in `deploy/compose/`.

## What you need

- A Linux machine (amd64 or arm64) with Docker Engine and Compose v2. For the sizes: 1 CPU and 2 GiB for `small`,
  2 CPU and 8 GiB for `medium`, 2 CPU and 16 GiB for `large` (rrotor's limit, plus room for the OS, Docker and
  Caddy), and the disk for `/data` (3, 10 or 20 GiB).
- A DNS name, e.g. `rrotor.acme.com`, with an A (or AAAA) record pointing at the machine.
- Ports 80 and 443 open to it from the internet: 443 for callers, 80 for Let's Encrypt's check and the redirect to
  HTTPS.
- Outbound HTTPS to `ghcr.io` and Let's Encrypt, and to your own server if you set one
  ([README](README.md#what-it-reaches-outbound)).
- On Ubuntu 23.10 or later (24.04 included), user namespaces allowed:

```sh
echo 'kernel.apparmor_restrict_unprivileged_userns = 0' | sudo tee /etc/sysctl.d/60-rrotor-userns.conf
sudo sysctl --system
```

## Start it

1. Make a runtime key for each caller and take its SHA-256:

```sh
KEY=$(openssl rand -hex 32); echo "$KEY"      # the key: give it to the caller
printf %s "$KEY" | sha256sum | cut -d' ' -f1  # its hash: for RROTOR_KEYS_SHA256
```

2. Put the files on the machine:

```sh
git clone --depth 1 https://github.com/glyphh-ai/rrotor.git && cd rrotor/deploy/compose
cp .env.example .env    # fill in RROTOR_PUBLIC_HOST and RROTOR_KEYS_SHA256
chmod 600 .env
```

3. Start:

```sh
docker compose up -d
```

4. Check it: `docker compose ps` shows rrotor `healthy`; `docker compose logs caddy` shows the certificate obtained;
   `curl https://<public host>/healthz` answers. Then add `https://<public host>/mcp` as a connector in an MCP
   client, with the runtime key as its bearer token.

No licence key, no account and no server are needed. With a server of your own, set `RROTOR_SERVER`,
`RROTOR_RUNTIME_ID` and `RROTOR_RUNTIME_TOKEN` in `.env` too ([README](README.md#with-your-own-server)).

## What is in the files

| File | What |
|---|---|
| `docker-compose.yml` | rrotor (`RROTOR_MODE=self`, `.env`, `/data` on the named volume `rrotor-data`, the three security options, a read-only root with a tmpfs `/tmp`, restart unless stopped, a health check on `/healthz`) and Caddy (ports 80 and 443, its certificates on `caddy-data`); each one's log kept by Docker's `json-file` driver, 10 MB a file, five files |
| `Caddyfile` | Serve `RROTOR_PUBLIC_HOST` over HTTPS and pass every request to `rrotor:7777` |
| `.env.example` | The settings: public host, the runtime keys' hashes, version, size; commented, your own server with the runtime's id and token there, the cluster's settings, a drain to your OpenTelemetry collector (`OTEL_EXPORTER_OTLP_ENDPOINT`, `OTEL_EXPORTER_OTLP_HEADERS`, …), `RROTOR_SERVER_LOGS`, `RROTOR_LOG_PAYLOADS` and the audit log's retention ([Logs, audit and drains](README.md#logs-audit-and-drains)) |
| `docker-compose.airgap.yml`, `Caddyfile.airgap` | The air-gapped overlay (below) |
| `docker-compose.cluster.yml`, `Caddyfile.cluster` | Three nodes and Caddy on one machine, to try a cluster ([below](#a-cluster)) |
| `docker-compose.node.yml` | One node of a cluster across machines, behind your load balancer ([below](#a-cluster)) |

rrotor's port is not published: only Caddy reaches it, on the Compose network. To put your own load balancer or
reverse proxy in front instead of Caddy, remove the `caddy` service and publish rrotor's 7777 to it on a private
address; it must end TLS and pass the `Host` header through.

## Size

Set `RROTOR_CPUS` and `RROTOR_MEMORY` in `.env`: `1` and `1g` (small), `2` and `4g` (medium), `2` and `8g` (large).

## Air-gapped

No route to Let's Encrypt or a registry. rrotor itself needs nothing from outside: with no `RROTOR_SERVER` it has
no link and calls nobody, so an air-gapped rrotor is the ordinary setup. What differs is Caddy, which serves a
certificate you supply, and the images, which you carry in.

1. **Bring the images in.** On a machine with access, pin a version and save both images:

```sh
docker pull ghcr.io/glyphh-ai/rrotor:<version> && docker pull caddy:2
docker save ghcr.io/glyphh-ai/rrotor:<version> caddy:2 | gzip > rrotor-images.tar.gz
```

   Carry `rrotor-images.tar.gz` and `deploy/compose/` across, then `docker load < rrotor-images.tar.gz`, and set
   `RROTOR_VERSION=<version>` in `.env` (not `latest`).

2. **The certificate.** Your certificate for the public host, its full chain in `certs/tls.crt` and its key in
   `certs/tls.key` (readable by the container; Caddy runs as root in its image).
3. **Start with the overlay**, which points Caddy at `certs/` and holds the link off whatever `.env` says:

```sh
docker compose -f docker-compose.yml -f docker-compose.airgap.yml up -d
```

There is no key to fetch and nothing to renew. Callers use runtime keys (`RROTOR_KEYS_SHA256` in `.env`).

## A cluster

Several nodes of one runtime ([README, A cluster](README.md#a-cluster)). Both files reuse `docker-compose.yml`'s
rrotor (`extends`) and need, in `.env`, the secret:

```sh
echo "RROTOR_CLUSTER_SECRET=$(openssl rand -base64 32)" >> .env
```

Any number of nodes, with no key. `RROTOR_CLUSTER_HA=on` in `.env` (the same on every node) makes the cluster elect
its head; `off`, the default, you move it by hand with `rrotord cluster promote`
([README](README.md#elected-heads-rrotor_cluster_haon)).

**To try one, on one machine:** `docker-compose.cluster.yml` runs `rrotor-0`, `rrotor-1` and `rrotor-2`, each with
its own volume (`rrotor-cluster_rrotor-<n>-data`) and node id, finding each other by
`RROTOR_CLUSTER_PEERS=rrotor-0:7778,rrotor-1:7778,rrotor-2:7778`, `rrotor-0` the head; Caddy
(`Caddyfile.cluster`) balances over the nodes whose `/readyz` answers 200. One machine is still one failure: this is
not high availability. Give the machine three times rrotor's memory.

```sh
docker compose -f docker-compose.cluster.yml up -d
docker compose -f docker-compose.cluster.yml ps     # each node healthy; Caddy sends only to the ready ones
```

**For high availability, one node per machine:** `docker-compose.node.yml` on each of N machines (rrotor alone,
ports 7777 and 7778 published), the same `.env` on each but for this machine's id and private address:

```sh
RROTOR_NODE_ID=rrotor-0
RROTOR_CLUSTER_ADVERTISE=10.0.1.10:7778
RROTOR_CLUSTER_PEERS=10.0.1.10:7778,10.0.2.10:7778,10.0.3.10:7778
RROTOR_CLUSTER_HEAD=rrotor-0     # optional: the node that makes the cluster the first time
```

then `docker compose -f docker-compose.node.yml up -d` on each. Open **7778 between the machines only**, and put a
load balancer in front of **7777** on every machine: it ends TLS for the public host, passes `Host` through, and
health-checks `GET /readyz` (the Terraform modules do this for you, [terraform.md](terraform.md#a-cluster)). A
missing setting stops Compose with its name.

Run the cluster's commands on a node: `docker compose -f docker-compose.node.yml exec rrotor rrotord cluster leave
rrotor-2` (or `exec rrotor-0` with the cluster file). Upgrade one node at a time: the others serve meanwhile (writes wait while the head restarts).

## Upgrade, back up, remove

- **Upgrade:** in the folder, `docker compose pull && docker compose up -d`. With `RROTOR_VERSION` unset the file runs
  `latest`, so that takes the newest release; with it set, set the new version in `.env` first. The volume is kept.
- **Auto update:** leave `RROTOR_VERSION` unset and run the same on a schedule, for example a crontab line (daily at
  04:00): `0 4 * * * cd /path/to/rrotor && docker compose pull -q && docker compose up -d`. Compose restarts rrotor only
  when the pull brought a new image; runs in flight then stop, so pick a quiet hour.
- **Back up:** [README, Backups](README.md#backups). The volume is `rrotor_rrotor-data`.
- **Remove:** `docker compose down` keeps the volumes; `docker compose down -v` deletes `/data` and Caddy's
  certificates too.
