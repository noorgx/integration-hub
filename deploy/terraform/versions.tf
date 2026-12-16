terraform {
  required_version = ">= 1.9"
  required_providers {
    aws           = { source = "hashicorp/aws", version = "~> 6.0" }
    random        = { source = "hashicorp/random", version = "~> 3.7" }
    temporalcloud = { source = "temporalio/temporalcloud", version = "~> 1.0" }
  }
}

provider "aws" {
  region = var.region
  default_tags { tags = { project = "integration-hub", managed_by = "terraform" } }
}

# Reads TEMPORAL_CLOUD_API_KEY from the environment.
provider "temporalcloud" {}
