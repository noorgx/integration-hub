variable "region" {
  type    = string
  default = "eu-west-1"
}

variable "name" {
  type    = string
  default = "integration-hub"
}

variable "image_tag" {
  type    = string
  default = "0.1.0"
}

variable "temporal_ca_cert" {
  type        = string
  description = "PEM CA certificate the workers' mTLS client certificates chain to."
}

variable "webhook_cidrs" {
  type        = list(string)
  description = "Provider egress ranges allowed to reach /webhooks (published by each provider)."
  default     = ["0.0.0.0/0"]
}

variable "acm_certificate_arn" {
  type        = string
  description = "ACM certificate for the hub's public hostname."
}
