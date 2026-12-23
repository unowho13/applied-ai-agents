#!/usr/bin/env bash
# Turn persona eval runs ON or OFF for the P2P sign-in app (p2p-agent-<env>), in Azure Cloud Shell as admin.
#   bash evals/harness/evals-access.sh dev on    before running evals/harness/run.py on your PC
#   bash evals/harness/evals-access.sh dev off   right after (closes the local browser sign-in again)
# ON: allows browser sign-in from a local script (public client + http://localhost), and adds the delegated
#     Power Platform API permission CopilotStudio.Copilots.Invoke with admin consent, so the harness can call the
#     published Copilot Studio agent as a persona. OFF: removes the public-client setting and the localhost
#     redirect. The Power Platform consent stays (harmless without public-client sign-in).
set -euo pipefail
ENV="${1:?usage: evals-access.sh dev|prod on|off}"; MODE="${2:?usage: evals-access.sh dev|prod on|off}"
APP_ID=$(python3 -c "import json,sys;print(json.load(open(sys.argv[1]))[sys.argv[2]]['signInAppClientId'])" \
  "$(dirname "$0")/../../endpoints/p2p-bot/settings.json" "$ENV" 2>/dev/null || true)
[ -n "$APP_ID" ] || APP_ID=$(az ad app list --display-name "p2p-agent-$ENV" --query "[0].appId" -o tsv)
APP_OBJ=$(az ad app show --id "$APP_ID" --query id -o tsv)
echo "Sign-in app: $APP_ID"

if [ "$MODE" = "off" ]; then
  az ad app update --id "$APP_ID" --set isFallbackPublicClient=false
  az rest --method patch --url "https://graph.microsoft.com/v1.0/applications/$APP_OBJ" \
    --headers 'Content-Type=application/json' --body '{"publicClient":{"redirectUris":[]}}'
  echo "Eval sign-in OFF."; exit 0
fi

az ad app update --id "$APP_ID" --set isFallbackPublicClient=true --public-client-redirect-uris http://localhost

PP=8578e004-a5c6-46e7-913e-12f58912df43   # Power Platform API (first-party app)
az ad sp show --id $PP > /dev/null 2>&1 || az ad sp create --id $PP > /dev/null
SCOPE_ID=$(az ad sp show --id $PP --query "oauth2PermissionScopes[?value=='CopilotStudio.Copilots.Invoke'].id | [0]" -o tsv)
[ -n "$SCOPE_ID" ] || { echo "CopilotStudio.Copilots.Invoke not found on the Power Platform API"; exit 1; }
az ad app permission add --id "$APP_ID" --api $PP --api-permissions "$SCOPE_ID=Scope" 2>/dev/null || true
CLIENT_SP=$(az ad sp show --id "$APP_ID" --query id -o tsv); RES_SP=$(az ad sp show --id $PP --query id -o tsv)
EXISTING=$(az rest --method get --url "https://graph.microsoft.com/v1.0/oauth2PermissionGrants?\$filter=clientId%20eq%20'$CLIENT_SP'%20and%20resourceId%20eq%20'$RES_SP'" --query "value[0].id" -o tsv)
if [ -z "$EXISTING" ]; then
  az rest --method post --url "https://graph.microsoft.com/v1.0/oauth2PermissionGrants" --headers 'Content-Type=application/json' \
    --body "{\"clientId\":\"$CLIENT_SP\",\"consentType\":\"AllPrincipals\",\"resourceId\":\"$RES_SP\",\"scope\":\"CopilotStudio.Copilots.Invoke\"}" > /dev/null
fi
echo "Eval sign-in ON. Run the harness, then: bash evals/harness/evals-access.sh $ENV off"
