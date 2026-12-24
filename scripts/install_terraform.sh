#!/usr/bin/env bash
# Install the pinned Terraform version (TF_VERSION, TF_SHA256) for a GitHub Actions job.
set -euo pipefail
tmp=$(mktemp -d)
curl -sSfo "$tmp/tf.zip" "https://releases.hashicorp.com/terraform/${TF_VERSION}/terraform_${TF_VERSION}_linux_amd64.zip"
echo "${TF_SHA256}  $tmp/tf.zip" | sha256sum -c -
unzip -oq "$tmp/tf.zip" terraform -d "$tmp"
sudo install -m 755 "$tmp/terraform" /usr/local/bin/terraform
terraform version
