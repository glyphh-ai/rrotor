# rrotor with Docker Compose

> The public copy customers use lives in [glyphh-ai/glyphh/deploy](https://github.com/glyphh-ai/glyphh/tree/main/deploy) (compose, helm, terraform): every change to `deploy/` here must be made there too, kept in step.

One machine: rrotor, and Caddy in front of it for HTTPS. The full guide is `docs/self-hosting/compose.md`.

1. Copy `.env.example` to `.env` and fill in the public host and `RROTOR_KEYS_SHA256`, the SHA-256 of each runtime
   key that may call it (a key is a random string you make: `openssl rand -hex 32`). No licence key, no account and
   no server are needed; a server of your own is optional (`RROTOR_SERVER`, with the runtime's id and token there).
2. Point the public host's DNS at this machine, with ports 80 and 443 open to it.
3. Start it:

```sh
docker compose up -d
```

The runtime's connector is then at `https://<public host>/mcp`. To upgrade, `docker compose pull && docker compose up
-d` in this folder (`latest` unless `RROTOR_VERSION` is set); to have it done by itself, that on a schedule (a crontab
line: `docs/self-hosting/compose.md`, "Upgrade, back up, remove"). Linux hosts on Ubuntu 23.10 or later first need
`sudo sysctl -w kernel.apparmor_restrict_unprivileged_userns=0` (kept in `/etc/sysctl.d/`), or the sandbox cannot start.

**Air-gapped:** rrotor itself needs nothing from outside (with no `RROTOR_SERVER` it calls nobody). Put your
certificate and key in `certs/tls.crt` and `certs/tls.key`, and start with the overlay, which holds the link off and
has Caddy serve that certificate:

```sh
docker compose -f docker-compose.yml -f docker-compose.airgap.yml up -d
```

**A cluster** (any number of nodes; `RROTOR_CLUSTER_SECRET` in `.env`, `openssl rand -base64 32`; `RROTOR_CLUSTER_HA=on`
to have the nodes elect their head): to try one, three nodes and Caddy balancing over them on this machine,

```sh
docker compose -f docker-compose.cluster.yml up -d
```

For high availability, `docker-compose.node.yml` on each of several machines, with `RROTOR_NODE_ID`,
`RROTOR_CLUSTER_ADVERTISE` and `RROTOR_CLUSTER_PEERS` in each `.env`, port 7778 open between them only and your load
balancer in front of port 7777. See `docs/self-hosting/compose.md`, "A cluster".
