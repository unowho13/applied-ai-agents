# Procurement Assistant infrastructure (P2P Internal Azure Agent)

A permission-aware Teams agent over the Corvane procure-to-pay demo data (Azure SQL + SharePoint). Built as a
**custom engine agent** (Microsoft 365 Agents SDK) so the signed-in user's identity reaches the data: Teams does
not forward the user's token to Foundry-published agents, so the bot does the on-behalf-of (OBO) exchange itself. Bot code: [endpoints/p2p-bot](../../endpoints/p2p-bot/README.md). Write-up: [Building a permission-aware internal AI agent in Microsoft Teams](https://applied-ai-center.com/insights/permission-aware-internal-ai-agent-teams/), and for why every Azure change goes through Bicep: [Azure portal vs CLI vs Bicep](https://applied-ai-center.com/insights/azure-portal-vs-cli-vs-bicep/).

```
Teams user ──SSO──▶ Azure Bot (F0) ──▶ Function app (bot, Agents SDK) ──model call──▶ Foundry project (rg-agents-<env>, reused)
                                          │ OBO token as the user
                                          ├──▶ Azure SQL (row-level security decides rows)
                                          └──▶ SharePoint via Graph, delegated Sites.Selected (site grant ∩ user's own access)
```

| What | Where |
|---|---|
| Function app, bot identity, Azure Bot + Teams channel, Azure SQL (free offer), Key Vault, monitoring, roles, $5 budget | `main.bicep` |
| Names, region, tags | `<env>.bicepparam` |
| Admin object ID + sign-in name, deploy principal ID | GitHub variables in environment `p2p-<env>-infra` |
| Foundry access for this agent (reuses the site assistant's model deployment) | `infra/main.bicep` param `foundryConsumerIds` (agents stack) |
| Sign-in app registration (SSO + OBO), OAuth connection | Later step (script run by Joel; not in the GitHub identity's reach) |
| SQL schema, data, users, row-level security | Later step |

## Why the design choices
- **Own resource group per env**: separate budget, blast radius and deploy identity from the site assistant.
- **Reused Foundry deployment**: the subscription's gpt-4.1-mini quota (200K TPM) is fully used by the site assistant (dev 100K + prod 100K).
- **No secrets**: the bot authenticates as a user-assigned managed identity; SQL is Entra-only (no passwords).
- **SQL free offer** with `AutoPause` when the monthly free amount runs out, so the database never bills.
- **Firewall "Allow Azure services"**: Flex Consumption has no fixed outbound IP. Access is still Entra-only and row-level security limits each user.

## One-time setup per environment (Joel, by hand, once)
0. Subscription (once, as Owner): `az provider register --namespace Microsoft.BotService` (new subscriptions are not registered for Azure Bot).
1. Resource group `rg-p2p-<env>` in East US 2 with the 5 tags (`workload=p2p-agent`, `env`, `owner`, `costCenter`, `dataClassification=demo-fictional`).
2. User-assigned identity `id-github-p2p-<env>-infra` (in that resource group) with a federated credential: GitHub, repo `unowho13/applied-ai-agents`, entity **Environment** `p2p-<env>-infra`.
3. On `rg-p2p-<env>`, give that identity **Contributor** and **Role Based Access Control Administrator**, the second limited by condition to: Storage Blob Data Owner, Key Vault Secrets User, Key Vault Secrets Officer, Monitoring Metrics Publisher, Website Contributor.
4. GitHub environment `p2p-<env>-infra`: required reviewer (you), `main` branch only; variables `AZURE_CLIENT_ID` (the identity's client ID), `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID`, `ADMIN_OBJECT_ID` (your user object ID), `ADMIN_LOGIN` (your UPN), `DEPLOY_PRINCIPAL_ID` (empty for now); secret `BUDGET_EMAILS`.

## Running it
Actions > Infra P2P (Bicep) > Run workflow > env + mode. Always run **what-if** first and read it; **apply** waits for the reviewer.

After the first apply: copy `functionPrincipalId` from the outputs into `foundryConsumerIds` in `infra/<env>.bicepparam` (agents stack) and run that stack's what-if/apply, so the bot can call the shared model.

## Sign-in app registration (Joel, once per environment, after the first apply)
In Azure Cloud Shell (Bash), signed in as Global Admin:
```
curl -fsSLO https://raw.githubusercontent.com/unowho13/applied-ai-agents/main/infra/p2p/register-bot-app.sh
bash register-bot-app.sh dev
```
Creates `p2p-agent-<env>`: Teams SSO (`api://botid-<bot identity client ID>`), delegated Graph Sites.Selected + Azure SQL user_impersonation (admin-consented), a federated credential trusting the bot's managed identity (no client secret), and assignment required with only the admin + 5 personas. Read the script before running it.

## Load SQL data + row-level security (Joel, from your PC, once per environment)
The database is Entra-only and you are its admin. Row-level security applies to everyone, **including you**: as admin you see no purchasing rows. That is the point.

1. `git pull` in your clone, then regenerate (the security script changed): `python demo-data/procure-to-pay/generate.py --domain HillsLab.onmicrosoft.com`
2. Install the SQL command line once: `winget install -e --id Microsoft.Sqlcmd` (new PowerShell window afterwards).
3. Portal > SQL server `sql-p2p-<env>-cus-1187` > Networking > **Add your client IPv4 address** > Save (remove it again when done).
4. From the repo root, run each file in order (a browser sign-in may open; the first connection can take ~1 minute while the paused database wakes up, so just re-run on a timeout):
```
$S = "tcp:sql-p2p-dev-cus-1187.database.windows.net,1433"; $D = "sqldb-p2p-dev"; $U = "<your admin UPN>"
sqlcmd -S $S -d $D -U $U --authentication-method ActiveDirectoryInteractive -b -i demo-data/procure-to-pay/out/sql/schema.sql
sqlcmd -S $S -d $D -U $U --authentication-method ActiveDirectoryInteractive -b -i demo-data/procure-to-pay/out/sql/data.sql
sqlcmd -S $S -d $D -U $U --authentication-method ActiveDirectoryInteractive -b -i demo-data/procure-to-pay/out/sql/security.sql
sqlcmd -S $S -d $D -U $U --authentication-method ActiveDirectoryInteractive -i infra/p2p/sql/verify-rls.sql
```
5. Remove your IP from the server's Networking page.

`verify-rls.sql` prints what each persona sees. Expected: admin 0 rows, finance everything, Lena only `DE-MFG`, the two directors only their department in 4 countries, Tom 0.

### Administering access (who sees what)
Access lives in one table, `p2p.UserAccess` (UPN, persona, cost center), read only by the security functions. To give someone access: `CREATE USER [upn] FROM EXTERNAL PROVIDER; ALTER ROLE p2p_reader ADD MEMBER [upn];` then insert one `UserAccess` row per cost center. To remove: delete their rows (instant) and `DROP USER`. No one but the admin can read or change `UserAccess`.
