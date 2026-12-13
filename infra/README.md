# Infrastructure (Bicep)

`main.bicep` describes one agents environment in one resource group. `dev.bicepparam` matches what was built by hand in the portal, so a what-if on dev should show little or no change. `prod.bicepparam` builds prod from scratch.

| What | Where it comes from |
|---|---|
| Storage, Function app (Flex), Key Vault, App Insights, Foundry account/project/model, roles, $5 budget | `main.bicep` |
| Names, region, CORS, model capacity | `<env>.bicepparam` |
| Admin object ID, deploy identity principal ID | GitHub variables `ADMIN_OBJECT_ID`, `DEPLOY_PRINCIPAL_ID` in environment `agents-<env>-infra` |
| Budget alert emails | GitHub secret `BUDGET_EMAILS` (comma list) in the same environment |
| Turnstile secret | Added to Key Vault by hand. Never in the repo |
| App settings (caps, prices, agent name) | `deploy-chat.yml`, from `agent.json` and `limits.json` |

## Running it
Actions > Infra (Bicep) > Run workflow > pick env and mode. Always run **what-if** first and read it. **apply** waits for the environment's reviewer.

## One-time setup per environment (by hand, once)
1. Resource group `rg-agents-<env>` with the 5 tags.
2. User-assigned identity `id-github-agents-<env>-infra` with a federated credential for GitHub environment `agents-<env>-infra`.
3. On the resource group, give it **Contributor** and **Role Based Access Control Administrator**, the second limited by condition to these roles: Storage Blob Data Owner, Storage Table Data Contributor, Key Vault Secrets User, Key Vault Secrets Officer, Monitoring Metrics Publisher, Website Contributor, Foundry User.
4. GitHub environment `agents-<env>-infra`: required reviewer, `main` only, variables `AZURE_CLIENT_ID`, `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID`, `ADMIN_OBJECT_ID`, `DEPLOY_PRINCIPAL_ID`, secret `BUDGET_EMAILS`.

## Known limits
- A Bicep deploy replaces the Function app's settings list. The workflow re-runs `deploy-chat.yml` after a dev apply to put the app's settings back.
- `hostnameScope`, the plan name and the budget start date can't change after creation.
- The Foundry role is looked up by name ("Foundry User") at deploy time, so a rename shows up as a clear failure, not a wrong grant.

## Prod specifics
- `prod.bicepparam` sets `createDeployIdentity = true`: Bicep creates `id-github-agents-prod` and its federated credential for GitHub environment `agents-prod`. Its client ID is in the apply outputs (`deployClientId`); put it in the `agents-prod` environment as `AZURE_CLIENT_ID`.
- Prod deploys are manual: Actions > Deploy chat > Run workflow > env `prod`. They wait for the `agents-prod` reviewer.

## Subscription guardrails (`subscription/guardrails.bicep`)
One-time, subscription-wide cost guardrails: a $25/month budget for the whole subscription (alerts only), allowed regions (East US, East US 2, Central US, plus global), and a block list of expensive resource types (VMs, AKS, container instances, Batch, Databricks, firewalls and so on).

- Deployed **by hand by the subscription Owner** in Cloud Shell, never by a workflow. The GitHub identities stay limited to one resource group on purpose.
- Steps: upload the file to Cloud Shell, run the `what-if` command at the top of the file, read it, then run `create`.
- To use a blocked type or a new region: edit the list, open a PR, and redeploy. Existing resources are never deleted by policy. Deny only applies to new creates and updates.
- Limit: anyone signed in as the Owner can remove these. They stop mistakes and lower-privileged identities; phishing-resistant MFA on the Owner account is the real control.
