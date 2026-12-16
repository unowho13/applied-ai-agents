#!/usr/bin/env bash
# One-time (per environment): the Entra app registration the P2P bot uses for Teams single sign-on and
# on-behalf-of (OBO) tokens to Azure SQL and SharePoint. Run by Joel in Azure Cloud Shell (Bash), signed in
# as the Global Admin. NOT run by GitHub: creating app registrations needs directory rights CI must never have.
#
# What it creates (idempotent; safe to re-run):
#   App "p2p-agent-<env>"  single tenant, NO client secret
#     - Exposes api://botid-<bot identity client ID> with scope access_as_user (Teams SSO format),
#       pre-authorized for the Teams desktop/mobile and web clients
#     - Delegated permissions: Microsoft Graph openid, profile, offline_access, Sites.Selected;
#       Azure SQL Database user_impersonation. Admin-consented. Nothing application-level.
#     - Federated credential trusting the bot's managed identity (id-p2p-bot-<env>), so the bot proves
#       itself with its managed identity instead of a secret
#     - Redirect URI for the Azure Bot OAuth connection
#   Enterprise app: assignment required; only Joel and the 5 persona users can sign in
#
# Usage:  bash register-bot-app.sh dev
set -euo pipefail
ENV="${1:?usage: register-bot-app.sh dev|prod}"
RG="rg-p2p-$ENV"
APP_NAME="p2p-agent-$ENV"
TENANT_ID=$(az account show --query tenantId -o tsv)
DOMAIN=$(az rest --method get --url 'https://graph.microsoft.com/v1.0/domains' --query "value[?isInitial].id | [0]" -o tsv)

GRAPH=00000003-0000-0000-c000-000000000000
SQL=022907d3-0f1b-48f7-badc-1ba6abab6d66            # Azure SQL Database
TEAMS_CLIENTS=(1fec8e78-bce4-4aaf-ab1b-5451cc387264 5e3ce6c0-2b1f-4285-8d4b-75ee78787346)  # Teams desktop/mobile, Teams web
PERSONAS=(amara.okafor daniel.reyes lena.hoffmann yui.tanaka tom.whitfield)

BOT_CLIENT_ID=$(az identity show -g "$RG" -n "id-p2p-bot-$ENV" --query clientId -o tsv)
BOT_PRINCIPAL_ID=$(az identity show -g "$RG" -n "id-p2p-bot-$ENV" --query principalId -o tsv)
echo "Bot identity: client $BOT_CLIENT_ID, principal $BOT_PRINCIPAL_ID"

scope_id() { # $1 = resource appId, $2 = delegated scope name
  az ad sp show --id "$1" --query "oauth2PermissionScopes[?value=='$2'].id | [0]" -o tsv
}

# 1. App registration
APP_ID=$(az ad app list --display-name "$APP_NAME" --query "[0].appId" -o tsv)
if [ -z "$APP_ID" ]; then
  APP_ID=$(az ad app create --display-name "$APP_NAME" --sign-in-audience AzureADMyOrg \
           --web-redirect-uris "https://token.botframework.com/.auth/web/redirect" --query appId -o tsv)
  echo "Created $APP_NAME ($APP_ID)"
else
  echo "Exists: $APP_NAME ($APP_ID)"
fi
APP_OBJ=$(az ad app show --id "$APP_ID" --query id -o tsv)

# 2. Expose the API for Teams SSO: api://botid-<bot client id>, scope access_as_user, Teams clients pre-authorized
SCOPE_ID=$(az ad app show --id "$APP_ID" --query "api.oauth2PermissionScopes[?value=='access_as_user'].id | [0]" -o tsv)
[ -n "$SCOPE_ID" ] || SCOPE_ID=$(python3 -c 'import uuid; print(uuid.uuid4())')
SCOPE_JSON="{
      \"id\": \"$SCOPE_ID\", \"value\": \"access_as_user\", \"type\": \"User\", \"isEnabled\": true,
      \"adminConsentDisplayName\": \"Use the P2P agent as you\",
      \"adminConsentDescription\": \"Lets Teams sign you in to the P2P agent, which then reads only the data you may see.\",
      \"userConsentDisplayName\": \"Use the P2P agent as you\",
      \"userConsentDescription\": \"Lets Teams sign you in to the P2P agent, which then reads only the data you may see.\"
    }"
# Graph rejects pre-authorizing a scope in the same call that creates it, so: (a) URI + scope, then (b) pre-authorize.
az rest --method patch --url "https://graph.microsoft.com/v1.0/applications/$APP_OBJ" --headers 'Content-Type=application/json' --body "{
  \"identifierUris\": [\"api://botid-$BOT_CLIENT_ID\"],
  \"api\": { \"requestedAccessTokenVersion\": 2, \"oauth2PermissionScopes\": [$SCOPE_JSON] }
}"
PREAUTH=$(for c in "${TEAMS_CLIENTS[@]}"; do printf '{"appId":"%s","delegatedPermissionIds":["%s"]},' "$c" "$SCOPE_ID"; done)
az rest --method patch --url "https://graph.microsoft.com/v1.0/applications/$APP_OBJ" --headers 'Content-Type=application/json' --body "{
  \"api\": { \"preAuthorizedApplications\": [${PREAUTH%,}] }
}"
echo "Exposed api://botid-$BOT_CLIENT_ID (access_as_user), Teams clients pre-authorized"

# 3. Delegated permissions only (on behalf of the signed-in user)
# A new tenant may not have the Azure SQL Database service principal yet; create it so its scopes can be read.
az ad sp show --id $SQL > /dev/null 2>&1 || az ad sp create --id $SQL > /dev/null
G_OPENID=$(scope_id $GRAPH openid); G_PROFILE=$(scope_id $GRAPH profile); G_OFFLINE=$(scope_id $GRAPH offline_access)
G_SITES=$(scope_id $GRAPH Sites.Selected); S_IMP=$(scope_id $SQL user_impersonation)
for v in G_OPENID G_PROFILE G_OFFLINE G_SITES S_IMP; do [ -n "${!v}" ] || { echo "Could not look up $v"; exit 1; }; done
az rest --method patch --url "https://graph.microsoft.com/v1.0/applications/$APP_OBJ" --headers 'Content-Type=application/json' --body "{
  \"requiredResourceAccess\": [
    {\"resourceAppId\": \"$GRAPH\", \"resourceAccess\": [
      {\"id\": \"$G_OPENID\", \"type\": \"Scope\"}, {\"id\": \"$G_PROFILE\", \"type\": \"Scope\"},
      {\"id\": \"$G_OFFLINE\", \"type\": \"Scope\"}, {\"id\": \"$G_SITES\", \"type\": \"Scope\"}]},
    {\"resourceAppId\": \"$SQL\", \"resourceAccess\": [{\"id\": \"$S_IMP\", \"type\": \"Scope\"}]}
  ]
}"
echo "Delegated permissions set: Graph openid/profile/offline_access/Sites.Selected, Azure SQL user_impersonation"

# 4. Federated credential: the bot's managed identity stands in for a client secret
if ! az ad app federated-credential list --id "$APP_ID" --query "[?name=='bot-mi-$ENV']" -o tsv | grep -q .; then
  az ad app federated-credential create --id "$APP_ID" --parameters "{
    \"name\": \"bot-mi-$ENV\",
    \"issuer\": \"https://login.microsoftonline.com/$TENANT_ID/v2.0\",
    \"subject\": \"$BOT_PRINCIPAL_ID\",
    \"audiences\": [\"api://AzureADTokenExchange\"],
    \"description\": \"P2P bot managed identity id-p2p-bot-$ENV (no client secret)\"
  }" > /dev/null
  echo "Federated credential added (trusts id-p2p-bot-$ENV)"
fi

# 5. Service principal, admin consent, assignment required, only Joel + 5 personas
az ad sp show --id "$APP_ID" > /dev/null 2>&1 || az ad sp create --id "$APP_ID" > /dev/null
SP_OBJ=$(az ad sp show --id "$APP_ID" --query id -o tsv)
sleep 10   # new service principals take a moment to be usable for consent
# Admin consent as tenant-wide delegated grants through Microsoft Graph. ("az ad app permission admin-consent"
# fails in Cloud Shell: its token audience is not supported by the Cloud Shell managed identity.)
grant() { # $1 = resource appId, $2 = space-separated scopes
  local RES_SP; RES_SP=$(az ad sp show --id "$1" --query id -o tsv)
  local EXISTING; EXISTING=$(az rest --method get --url "https://graph.microsoft.com/v1.0/oauth2PermissionGrants?\$filter=clientId%20eq%20'$SP_OBJ'%20and%20resourceId%20eq%20'$RES_SP'" --query "value[0].id" -o tsv)
  if [ -n "$EXISTING" ]; then
    az rest --method patch --url "https://graph.microsoft.com/v1.0/oauth2PermissionGrants/$EXISTING" --headers 'Content-Type=application/json' --body "{\"scope\":\"$2\"}"
  else
    az rest --method post --url "https://graph.microsoft.com/v1.0/oauth2PermissionGrants" --headers 'Content-Type=application/json' \
      --body "{\"clientId\":\"$SP_OBJ\",\"consentType\":\"AllPrincipals\",\"resourceId\":\"$RES_SP\",\"scope\":\"$2\"}" > /dev/null
  fi
}
grant $GRAPH "openid profile offline_access Sites.Selected"
grant $SQL "user_impersonation"
echo "Admin consent granted (delegated only)"
az ad sp update --id "$SP_OBJ" --set appRoleAssignmentRequired=true
ME=$(az ad signed-in-user show --query id -o tsv)
for u in "$ME" "${PERSONAS[@]}"; do
  [ "$u" = "$ME" ] && UID_=$u || UID_=$(az ad user show --id "$u@$DOMAIN" --query id -o tsv)
  az rest --method post --url "https://graph.microsoft.com/v1.0/servicePrincipals/$SP_OBJ/appRoleAssignedTo" \
    --headers 'Content-Type=application/json' \
    --body "{\"principalId\":\"$UID_\",\"resourceId\":\"$SP_OBJ\",\"appRoleId\":\"00000000-0000-0000-0000-000000000000\"}" \
    > /dev/null 2>&1 && echo "Assigned $u" || echo "Already assigned (or failed): $u"
done

echo
echo "Done. Send Claude these (not secrets):"
echo "  APP_ID=$APP_ID"
echo "  BOT_CLIENT_ID=$BOT_CLIENT_ID"
