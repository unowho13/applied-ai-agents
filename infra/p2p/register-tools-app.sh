#!/usr/bin/env bash
# One-time (per environment): the two Entra app registrations for the MCP tools server that Procurement Q&A
# (Copilot Studio) calls. Run by Joel in Azure Cloud Shell (Bash), signed in as the Global Admin, AFTER the infra
# apply created id-p2p-tools-<env>. NOT run by GitHub: creating app registrations needs directory rights CI must
# never have. Same pattern and gotchas as register-bot-app.sh.
#
# What it creates (idempotent; safe to re-run):
#   1. App "p2p-tools-<env>"  = the MCP server's identity (the portable agent core). NO client secret.
#      - Exposes api://<appId> with delegated scope access_as_user (the MCP server only accepts these tokens)
#      - Delegated permissions: Graph Sites.Selected, Azure SQL user_impersonation (admin-consented), used for
#        on-behalf-of tokens AS THE USER. Nothing application-level.
#      - Federated credential trusting the managed identity id-p2p-tools-<env> (stands in for a secret)
#      - Assignment required: only Joel and the 5 persona users
#   2. App "p2p-cps-connector-<env>" = the Copilot Studio custom connector's client (Microsoft's documented OBO
#      setup for connectors). This one NEEDS a client secret (Power Platform requires it). 90-day expiry; the
#      value is printed ONCE for you to paste into the connector. Never send it to Claude or commit it.
#      - Delegated permission on p2p-tools-<env> access_as_user (admin-consented, pre-authorized)
#      - Exposes its own scope and authorizes the Azure API Connections service (fe053c5f-...), per Microsoft's doc
#
# Usage:  bash register-tools-app.sh dev                      (first run: creates both apps, prints the secret)
#         bash register-tools-app.sh dev "<redirect URL>"     (second run: adds the connector's redirect URL,
#                                                               shown in the connector's Security tab after saving)
set -euo pipefail
ENV="${1:?usage: register-tools-app.sh dev|prod [connector-redirect-url]}"
REDIRECT="${2:-}"
RG="rg-p2p-$ENV"
TOOLS_NAME="p2p-tools-$ENV"
CONN_NAME="p2p-cps-connector-$ENV"
TENANT_ID=$(az account show --query tenantId -o tsv)
DOMAIN=$(az rest --method get --url 'https://graph.microsoft.com/v1.0/domains' --query "value[?isInitial].id | [0]" -o tsv)

GRAPH=00000003-0000-0000-c000-000000000000
SQL=022907d3-0f1b-48f7-badc-1ba6abab6d66            # Azure SQL Database
API_CONNECTIONS=fe053c5f-3692-4f14-aef2-ee34fc081cae # Azure API Connections (Power Platform connectors)
PERSONAS=(amara.okafor daniel.reyes lena.hoffmann yui.tanaka tom.whitfield)

MI_PRINCIPAL_ID=$(az identity show -g "$RG" -n "id-p2p-tools-$ENV" --query principalId -o tsv)
MI_CLIENT_ID=$(az identity show -g "$RG" -n "id-p2p-tools-$ENV" --query clientId -o tsv)
echo "Tools identity: client $MI_CLIENT_ID, principal $MI_PRINCIPAL_ID"

scope_id() { az ad sp show --id "$1" --query "oauth2PermissionScopes[?value=='$2'].id | [0]" -o tsv; }
patch() { az rest --method patch --url "https://graph.microsoft.com/v1.0/applications/$1" --headers 'Content-Type=application/json' --body "$2"; }
new_scope() { # $1 = app id, $2 = consent text -> prints scope JSON with a stable id
  local id; id=$(az ad app show --id "$1" --query "api.oauth2PermissionScopes[?value=='access_as_user'].id | [0]" -o tsv)
  [ -n "$id" ] || id=$(python3 -c 'import uuid; print(uuid.uuid4())')
  echo "{\"id\":\"$id\",\"value\":\"access_as_user\",\"type\":\"User\",\"isEnabled\":true,
    \"adminConsentDisplayName\":\"$2\",\"adminConsentDescription\":\"$2\",
    \"userConsentDisplayName\":\"$2\",\"userConsentDescription\":\"$2\"}"
}
ensure_app() { # $1 = display name -> prints appId
  local id; id=$(az ad app list --display-name "$1" --query "[0].appId" -o tsv)
  [ -n "$id" ] || id=$(az ad app create --display-name "$1" --sign-in-audience AzureADMyOrg --query appId -o tsv)
  echo "$id"
}
ensure_sp() { az ad sp show --id "$1" > /dev/null 2>&1 || az ad sp create --id "$1" > /dev/null; az ad sp show --id "$1" --query id -o tsv; }
grant() { # $1 = client SP object id, $2 = resource appId, $3 = scopes (tenant-wide delegated consent via Graph)
  local RES_SP; RES_SP=$(az ad sp show --id "$2" --query id -o tsv)
  local EXISTING; EXISTING=$(az rest --method get --url "https://graph.microsoft.com/v1.0/oauth2PermissionGrants?\$filter=clientId%20eq%20'$1'%20and%20resourceId%20eq%20'$RES_SP'" --query "value[0].id" -o tsv)
  if [ -n "$EXISTING" ]; then
    az rest --method patch --url "https://graph.microsoft.com/v1.0/oauth2PermissionGrants/$EXISTING" --headers 'Content-Type=application/json' --body "{\"scope\":\"$3\"}"
  else
    az rest --method post --url "https://graph.microsoft.com/v1.0/oauth2PermissionGrants" --headers 'Content-Type=application/json' \
      --body "{\"clientId\":\"$1\",\"consentType\":\"AllPrincipals\",\"resourceId\":\"$RES_SP\",\"scope\":\"$3\"}" > /dev/null
  fi
}

# ---------------- 1. p2p-tools-<env> ----------------
TOOLS_ID=$(ensure_app "$TOOLS_NAME"); TOOLS_OBJ=$(az ad app show --id "$TOOLS_ID" --query id -o tsv)
echo "Tools app: $TOOLS_NAME ($TOOLS_ID)"
TOOLS_SCOPE_JSON=$(new_scope "$TOOLS_ID" "Use the Corvane procurement tools as you")
TOOLS_SCOPE_ID=$(echo "$TOOLS_SCOPE_JSON" | python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])')
patch "$TOOLS_OBJ" "{\"identifierUris\":[\"api://$TOOLS_ID\"],\"api\":{\"requestedAccessTokenVersion\":2,\"oauth2PermissionScopes\":[$TOOLS_SCOPE_JSON]}}"

az ad sp show --id $SQL > /dev/null 2>&1 || az ad sp create --id $SQL > /dev/null
G_SITES=$(scope_id $GRAPH Sites.Selected); S_IMP=$(scope_id $SQL user_impersonation)
[ -n "$G_SITES" ] && [ -n "$S_IMP" ] || { echo "Could not look up Graph/SQL scopes"; exit 1; }
patch "$TOOLS_OBJ" "{\"requiredResourceAccess\":[
  {\"resourceAppId\":\"$GRAPH\",\"resourceAccess\":[{\"id\":\"$G_SITES\",\"type\":\"Scope\"}]},
  {\"resourceAppId\":\"$SQL\",\"resourceAccess\":[{\"id\":\"$S_IMP\",\"type\":\"Scope\"}]}]}"

if ! az ad app federated-credential list --id "$TOOLS_ID" --query "[?name=='tools-mi-$ENV']" -o tsv | grep -q .; then
  az ad app federated-credential create --id "$TOOLS_ID" --parameters "{
    \"name\": \"tools-mi-$ENV\", \"issuer\": \"https://login.microsoftonline.com/$TENANT_ID/v2.0\",
    \"subject\": \"$MI_PRINCIPAL_ID\", \"audiences\": [\"api://AzureADTokenExchange\"],
    \"description\": \"MCP tools server managed identity id-p2p-tools-$ENV (no client secret)\"}" > /dev/null
  echo "Federated credential added (trusts id-p2p-tools-$ENV)"
fi

TOOLS_SP=$(ensure_sp "$TOOLS_ID"); sleep 10
grant "$TOOLS_SP" $GRAPH "Sites.Selected"
grant "$TOOLS_SP" $SQL "user_impersonation"
az ad sp update --id "$TOOLS_SP" --set appRoleAssignmentRequired=true
ME=$(az ad signed-in-user show --query id -o tsv)
for u in "$ME" "${PERSONAS[@]}"; do
  [ "$u" = "$ME" ] && UID_=$u || UID_=$(az ad user show --id "$u@$DOMAIN" --query id -o tsv)
  az rest --method post --url "https://graph.microsoft.com/v1.0/servicePrincipals/$TOOLS_SP/appRoleAssignedTo" \
    --headers 'Content-Type=application/json' \
    --body "{\"principalId\":\"$UID_\",\"resourceId\":\"$TOOLS_SP\",\"appRoleId\":\"00000000-0000-0000-0000-000000000000\"}" \
    > /dev/null 2>&1 && echo "Assigned $u" || echo "Already assigned (or failed): $u"
done

# ---------------- 2. p2p-cps-connector-<env> ----------------
CONN_ID=$(ensure_app "$CONN_NAME"); CONN_OBJ=$(az ad app show --id "$CONN_ID" --query id -o tsv)
echo "Connector app: $CONN_NAME ($CONN_ID)"
CONN_SCOPE_JSON=$(new_scope "$CONN_ID" "Use the procurement tools connector as you")
CONN_SCOPE_ID=$(echo "$CONN_SCOPE_JSON" | python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])')
patch "$CONN_OBJ" "{\"identifierUris\":[\"api://$CONN_ID\"],\"api\":{\"requestedAccessTokenVersion\":2,\"oauth2PermissionScopes\":[$CONN_SCOPE_JSON]},
  \"requiredResourceAccess\":[{\"resourceAppId\":\"$TOOLS_ID\",\"resourceAccess\":[{\"id\":\"$TOOLS_SCOPE_ID\",\"type\":\"Scope\"}]}]}"
# Pre-authorizing needs a second call (Graph rejects it in the call that creates the scope).
patch "$CONN_OBJ" "{\"api\":{\"preAuthorizedApplications\":[{\"appId\":\"$API_CONNECTIONS\",\"delegatedPermissionIds\":[\"$CONN_SCOPE_ID\"]}]}}"
patch "$TOOLS_OBJ" "{\"api\":{\"preAuthorizedApplications\":[{\"appId\":\"$CONN_ID\",\"delegatedPermissionIds\":[\"$TOOLS_SCOPE_ID\"]}]}}"
if [ -n "$REDIRECT" ]; then
  patch "$CONN_OBJ" "{\"web\":{\"redirectUris\":[\"$REDIRECT\"]}}"
  echo "Redirect URL set on $CONN_NAME"
fi
CONN_SP=$(ensure_sp "$CONN_ID"); sleep 5
grant "$CONN_SP" "$TOOLS_ID" "access_as_user"
echo "Admin consent granted (delegated only)"

if [ -z "$REDIRECT" ] && [ "$(az ad app credential list --id "$CONN_ID" --query 'length(@)' -o tsv)" = "0" ]; then
  END=$(date -u -d '+90 days' +%F)
  SECRET=$(az ad app credential reset --id "$CONN_ID" --append --display-name "copilot-studio-connector" --end-date "$END" --query password -o tsv)
  echo
  echo "CLIENT SECRET for $CONN_NAME (expires $END). Paste it into the connector's Security tab NOW; it is shown once."
  echo "Do NOT send it to Claude, commit it or save it anywhere else:"
  echo "  $SECRET"
fi

echo
echo "Done. Send Claude these (not secrets):"
echo "  TOOLS_APP_ID=$TOOLS_ID"
echo "  CONNECTOR_APP_ID=$CONN_ID"
echo "  TOOLS_MI_CLIENT_ID=$MI_CLIENT_ID"
