#!/usr/bin/env bash
# Can this AWS account run Site Q&A? Paste into CloudShell in the project's home Region.
# Asks three models and one embedding model one tiny question each (well under a cent), and creates then deletes three
# empty test items (a vector bucket, a GitHub sign-in entry, a function role). Prints no keys and no account number.
set -u
R=${AWS_REGION:-us-east-2}; N="site-qa-check-$RANDOM$RANDOM"
OIDC="token.actions.githubusercontent.com"
check() { # name, command...
  local name=$1 out; shift
  if out=$("$@" 2>&1); then echo "OK    $name"; return 0; fi
  echo "FAIL  $name: $(tr '\n' ' ' <<< "$out" | sed -E 's/[0-9]{12}/<account>/g' | cut -c1-260)"; return 1
}
ask() { aws bedrock-runtime converse --region "$R" --model-id "$1" --inference-config maxTokens=20 \
  --messages '[{"role":"user","content":[{"text":"Say OK"}]}]'; }
embed() { aws bedrock-runtime invoke-model --region "$R" --model-id amazon.titan-embed-text-v2:0 \
  --cli-binary-format raw-in-base64-out --body '{"inputText":"hello"}' /dev/null; }
echo "Region: $R"
check "model Nova 2 Lite (global)"      ask global.amazon.nova-2-lite-v1:0
check "model Nova Micro (US)"           ask us.amazon.nova-micro-v1:0
check "model Nova Lite (in Region)"     ask amazon.nova-lite-v1:0
check "model Claude Haiku 5.5 (global)" ask global.anthropic.claude-haiku-5-5
check "embeddings Titan V2"             embed
if check "search storage (S3 Vectors)" aws s3vectors create-vector-bucket --region "$R" --vector-bucket-name "$N"; then
  check "  cleaned up" aws s3vectors delete-vector-bucket --region "$R" --vector-bucket-name "$N"; fi
check "knowledge bases"  aws bedrock-agent list-knowledge-bases --region "$R"
check "guardrails"       aws bedrock list-guardrails --region "$R"
if aws iam list-open-id-connect-providers --output text 2>/dev/null | grep -q "$OIDC"; then
  echo "OK    GitHub sign-in entry already exists"
elif ARN=$(aws iam create-open-id-connect-provider --url "https://$OIDC" --client-id-list sts.amazonaws.com \
    --query OpenIDConnectProviderArn --output text 2>&1); then
  echo "OK    GitHub sign-in entry"
  check "  cleaned up" aws iam delete-open-id-connect-provider --open-id-connect-provider-arn "$ARN"
else echo "FAIL  GitHub sign-in entry: $(sed -E 's/[0-9]{12}/<account>/g' <<< "$ARN" | tr '\n' ' ' | cut -c1-260)"; fi
TRUST='{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Principal":{"Service":"lambda.amazonaws.com"},"Action":"sts:AssumeRole"}]}'
if check "function roles" aws iam create-role --role-name "$N" --assume-role-policy-document "$TRUST"; then
  check "  cleaned up" aws iam delete-role --role-name "$N"; fi
echo "Function limit: $(aws lambda get-account-settings --region "$R" --query AccountLimit.ConcurrentExecutions --output text 2>&1 | cut -c1-80)"
echo "Done. Copy everything from 'Region' down."
