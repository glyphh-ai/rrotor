# rrotor with Terraform

One VM running the Docker Compose package (`deploy/compose`), its `/data` on a separate disk that outlives the
instance: `aws/` (EC2, EBS, an Elastic IP, Session Manager instead of SSH) and `gcp/` (Compute Engine, a persistent
disk, a static address, OS Login). Each has a usage example in `examples/basic/`. The full guide is
`docs/self-hosting/terraform.md`.

```hcl
module "rrotor" {
  source              = "git::https://github.com/glyphh-ai/rrotor.git//deploy/terraform/aws?ref=<release>"
  public_host         = "rrotor.acme.com"
  runtime_keys_sha256 = ["<SHA-256 of a runtime key>"]
}
```

No licence key, no account and no server are needed: callers use runtime keys. With a server of your own, add
`server` and the runtime's `runtime_id` and `runtime_token` there.

Outputs: `connector_url`, `public_ip`, `instance_id`.

`node_count = 3` makes a cluster instead (`cluster_ha = true`: it elects its head): three VMs across zones, each running
`deploy/compose/docker-compose.node.yml`, the cluster secret in the cloud's secret store, port 7778 between the nodes
only, and an AWS Network Load Balancer or Google's external HTTPS load balancer in front, health-checking `/readyz`.
See `examples/cluster/`.
