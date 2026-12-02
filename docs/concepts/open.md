# Nothing is licensed

[Docs](../README.md) › Concepts

rrotor has no licence key, no tiers and no node limits, and nothing in it calls a server to ask what it may do.
Earlier releases read a signed key (`GLYPHH_LICENSE_KEY`, a key file, the link's `welcome`), sent a daily heartbeat
and answered `GET /v1/licence`: all of that is gone, and a key left in the environment or on `/data` is not read.
What a key used to gate is on for everyone:

- **A cluster of any number of nodes** starts with `RROTOR_CLUSTER=on` and no key ([the cluster](../operations/cluster.md)).
- **The audit log** is always kept on disk and read by `GET /v1/audit` and `audit_query`
  ([logs, audit and drains](../operations/observability.md)).
- **Elected heads** are a setting, `RROTOR_CLUSTER_HA=on` (default `off`: manual failover with `rrotord cluster
  promote`); `GET /v1/cluster` shows it as `ha` ([the cluster](../operations/cluster.md)).

The code carries no public key of its own (`rrotord/keys.py`): a part's signature is checked with
`RROTOR_RELEASE_PUBLIC_KEY` ([parts](parts.md)) and a work ticket's with `RROTOR_TICKET_PUBLIC_KEYS`
([the work routes](../reference/work-api.md)), both from the environment. The one limit a server can still set is a
hosted runtime's pause ([the link](../reference/link-protocol.md)); a self-hosted rrotor ignores it.
