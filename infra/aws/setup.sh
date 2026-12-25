#!/usr/bin/env bash
# One-time AWS setup for Site Q&A. Run in CloudShell, in the project's home Region:
#   bash <(curl -sSf https://raw.githubusercontent.com/unowho13/applied-ai-agents/<commit>/infra/aws/setup.sh) <commit>
# 1. Creates the bootstrap stack (GitHub sign-in, cost guard, state bucket, budget alert). Nothing in it bills by the hour.
# 2. Stores a random placeholder as the Turnstile secret, so the endpoint refuses every visitor until a real one is set.
# Safe to run again.
set -euo pipefail
COMMIT=${1:?"give the commit to install from"}
R=${AWS_REGION:?"run this in CloudShell"}
STACK=site-qa-bootstrap
read -rp "Email for AWS cost alerts: " EMAIL
T=$(mktemp)
curl -sSfo "$T" "https://raw.githubusercontent.com/unowho13/applied-ai-agents/$COMMIT/infra/aws/bootstrap.yaml"
echo "Creating the setup stack in $R (about a minute)..."
if ! aws cloudformation deploy --region "$R" --stack-name "$STACK" --template-file "$T" \
    --capabilities CAPABILITY_NAMED_IAM --no-fail-on-empty-changeset --parameter-overrides "AlertEmail=$EMAIL"; then
  echo "SETUP FAILED. Reasons (send these to Claude):"
  aws cloudformation describe-stack-events --region "$R" --stack-name "$STACK" --output text \
    --query 'StackEvents[?contains(ResourceStatus, `FAILED`)].[LogicalResourceId, ResourceStatusReason]' |
    sed -E 's/[0-9]{12}/<account>/g' | head -5
  exit 1
fi
P=/site-qa/dev/turnstile-secret
if aws ssm get-parameter --region "$R" --name "$P" >/dev/null 2>&1; then
  echo "Turnstile secret: already there, left alone"
else
  aws ssm put-parameter --region "$R" --name "$P" --type SecureString --tier Standard \
    --value "placeholder-$(openssl rand -hex 16)" >/dev/null
  echo "Turnstile secret: placeholder stored"
fi
echo
echo "SETUP DONE. Copy this value into GitHub (environment aws-dev, variable AWS_ROLE_ARN):"
aws cloudformation describe-stacks --region "$R" --stack-name "$STACK" --output text \
  --query 'Stacks[0].Outputs[?OutputKey==`DeployRoleArn`].OutputValue'
