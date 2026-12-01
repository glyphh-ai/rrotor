# rrotor Helm chart

One rrotor per release: a StatefulSet of one replica, its `/data` on its own volume, an Ingress at the one public
host; or, with `cluster.enabled=true`, `replicas` nodes (default 3) of one runtime behind the same Service and
Ingress (`cluster.ha=true`: they elect their head). No licence key, no account and no server are needed. The full
guide, with what the cluster must allow for the sandbox, is `docs/self-hosting/helm.md`.

```sh
helm install rrotor deploy/helm/rrotor -n rrotor --create-namespace \
  --set publicHost=rrotor.acme.com \
  --set 'runtime.keysSha256={<SHA-256 of a runtime key>}' \
  --set ingress.className=nginx --set ingress.certManagerClusterIssuer=letsencrypt
```

The connector is then at `https://<publicHost>/mcp`. With a server of your own, add `server=https://…` and the
runtime's `runtime.id` and `runtime.token` there.
