# rrotor on Google Cloud, in its own network, with its DNS record in Cloud DNS.
# Callers use runtime keys: give the SHA-256 of each (printf %s "$KEY" | sha256sum). No server, no licence key.
#   terraform init && terraform apply -var 'runtime_keys_sha256=["<sha256>"]'

terraform {
  required_providers {
    google = {
      source  = "hashicorp/google"
      version = ">= 5.0"
    }
  }
}

provider "google" {
  project = "acme-rrotor"
  region  = "europe-west2"
}

variable "runtime_keys_sha256" {
  type = list(string)
}

module "rrotor" {
  # From outside this repository: "git::https://github.com/glyphh-ai/rrotor.git//deploy/terraform/gcp?ref=<release>"
  source = "../.."

  project             = "acme-rrotor"
  region              = "europe-west2"
  zone                = "europe-west2-a"
  public_host         = "rrotor.acme.com"
  runtime_keys_sha256 = var.runtime_keys_sha256
  size                = "small"
  rrotor_version      = "latest"
  dns_managed_zone    = "acme-com"
}

output "connector_url" {
  value = module.rrotor.connector_url
}

output "public_ip" {
  value = module.rrotor.public_ip
}

output "instance_id" {
  value = module.rrotor.instance_id
}
