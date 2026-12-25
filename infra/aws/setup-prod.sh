#!/usr/bin/env bash
# One-time setup for the live (prod) agent. Run in CloudShell after setup.sh:
#   bash <(curl -sSf https://raw.githubusercontent.com/unowho13/applied-ai-agents/<commit>/infra/aws/setup-prod.sh) <commit>
# 1. Updates the dev sign-in so it can't touch prod. 2. Creates a separate sign-in for prod.
# 3. Stores prod's Turnstile secret key. Costs nothing. Safe to run again.
set -euo pipefail
COMMIT=${1:?"give the commit to install from"}
R=${AWS_REGION:?"run this in CloudShell"}
D=$(mktemp -d)
read -rp "Turnstile secret key for the live site: " K
[ "${#K}" -ge 20 ] || { echo "That is too short to be a secret key. Nothing changed; run this again."; exit 1; }
clear
for pair in site-qa-bootstrap:bootstrap site-qa-prod-role:prod-role; do
  stack=${pair%%:*}; file=${pair##*:}
  curl -sSfo "$D/$file.yaml" "https://raw.githubusercontent.com/unowho13/applied-ai-agents/$COMMIT/infra/aws/$file.yaml"
  echo "Setting up $stack..."
  # Existing settings, such as the alert email, are kept.
  if ! aws cloudformation deploy --region "$R" --stack-name "$stack" --template-file "$D/$file.yaml" \
      --capabilities CAPABILITY_NAMED_IAM --no-fail-on-empty-changeset; then
    echo "SETUP FAILED. Reasons (send these to Claude):"
    aws cloudformation describe-stack-events --region "$R" --stack-name "$stack" --output text \
      --query 'StackEvents[?contains(ResourceStatus, `FAILED`)].[LogicalResourceId, ResourceStatusReason]' |
      sed -E 's/[0-9]{12}/<account>/g' | head -5
    exit 1
  fi
done
aws ssm put-parameter --region "$R" --name /site-qa/prod/turnstile-secret --type SecureString --tier Standard \
  --overwrite --value "$K" >/dev/null
echo
echo "SETUP DONE. Turnstile secret saved (${#K} characters)."
echo "Copy this value into GitHub (environment aws-prod, secret AWS_ROLE_ARN):"
aws cloudformation describe-stacks --region "$R" --stack-name site-qa-prod-role --output text \
  --query 'Stacks[0].Outputs[?OutputKey==`DeployRoleArn`].OutputValue'
