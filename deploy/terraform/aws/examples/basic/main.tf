# rrotor on AWS, in its own VPC, with its DNS record in Route 53.
# Callers use runtime keys: give the SHA-256 of each (printf %s "$KEY" | sha256sum). No server, no licence key.
#   terraform init && terraform apply -var 'runtime_keys_sha256=["<sha256>"]'

terraform {
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = ">= 5.0"
    }
  }
}

provider "aws" {
  region = "eu-west-2"
}

variable "runtime_keys_sha256" {
  type = list(string)
}

module "rrotor" {
  # From outside this repository: "git::https://github.com/glyphh-ai/rrotor.git//deploy/terraform/aws?ref=<release>"
  source = "../.."

  public_host         = "rrotor.acme.com"
  runtime_keys_sha256 = var.runtime_keys_sha256
  size                = "small"
  rrotor_version      = "latest"
  route53_zone_id     = "Z0123456789EXAMPLE"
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
