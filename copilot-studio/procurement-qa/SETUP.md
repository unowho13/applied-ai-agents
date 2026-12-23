# Procurement Q&A (Copilot Studio): setup

The Copilot Studio twin of Procurement Q&A (Azure). Same data, same personas, same evals. The difference is the
platform (low-code designer, Claude Opus 4.8) and one extra capability: Copilot Studio's SharePoint knowledge
search across all documents.

Write-up: [Rebuilding a permission-aware AI agent in Copilot Studio on a portable MCP tools server](https://applied-ai-center.com/insights/permission-aware-ai-agent-copilot-studio-mcp/).
Architecture: [`docs/procurement-qa-copilot-studio/architecture.png`](../../docs/procurement-qa-copilot-studio/architecture.png).

```
Teams ──> Copilot Studio agent (Claude Opus 4.8, standard harness)
            ├─ MCP tools ──> custom connector (Entra ID, on-behalf-of) ──> MCP server (Azure Functions)
            │                                                             ├─ Azure SQL as the user (row-level security)
            │                                                             └─ SharePoint via Graph as the user (Sites.Selected)
            └─ SharePoint knowledge (Copilot Studio native, as the user)
```

The MCP server ([endpoints/p2p-mcp](../../endpoints/p2p-mcp)) runs the exact tool code the Azure agent uses, so
both agents read data the same way. Permissions stay in the data layer: SQL row-level security and SharePoint
permissions decide what each person sees, whichever agent asks.

Files here:
- `instructions.md`: paste into the agent's Instructions. A unit test keeps it in step with the Azure agent's.
- `connector.swagger.yaml`: import as the custom connector.

## One-time setup (dev)

Labels in the Microsoft portals change often. If one differs, look for the nearest match and tell Claude.

### 1. Azure (Joel approves each run)
1. Merge the PR, then run **Infra P2P** for dev: what-if, then apply. It creates the MCP Function app, its storage
   and the managed identity `id-p2p-tools-dev`. An apply resets the bot's app settings, so also re-run
   **Deploy P2P bot** afterwards.
2. In Azure Cloud Shell (Bash): `bash infra/p2p/register-tools-app.sh dev`
   - It prints a **client secret once**. Keep that Cloud Shell tab open until step 3.3. Don't send it to Claude.
   - Send Claude the three IDs it prints (not secrets). Claude fills in `endpoints/p2p-mcp/settings.json`.
3. SharePoint read access for the tools app, same as the Azure agent: re-enable `p2p-setup` sign-in, then run
   `./setup-sharepoint.ps1 -Environment dev -Tenant HillsLab -ClientId <p2p-setup id> -AgentAppId <TOOLS_APP_ID> -AgentName "p2p tools (dev)" -SkipUpload`,
   then disable `p2p-setup` sign-in again.
4. Run **Deploy P2P MCP server** for dev. The run summary shows the MCP URL.

### 2. Power Platform environment (built cheapest on purpose)
This build uses the tenant's **default environment**. A separate Sandbox (the enterprise way) was blocked: a new
environment with Dataverse needs 1 GB of unallocated tenant database capacity, and buying capacity or turning on
pay-as-you-go would break the bill guardrail. Mitigations: the agent and the connector are shared only with the
security group **Corvane P2P Users** (Joel + the 5 personas); pay-as-you-go stays off.
- The default environment had no Dataverse, and Copilot Studio refuses to create agents without it ("Dataverse
  isn't set up in this environment"). Power Platform admin center > Environments > default > **Add Dataverse**
  (English, USD), 5-15 minutes.
- What an enterprise would do instead: a dedicated dev and prod environment per workload (Sandbox + Production),
  Managed Environments, a DLP policy that allows the custom connector only there, solutions + pipelines to promote
  dev to prod, and default-environment routing so makers don't build in default.

### 2b. Allow the Claude models (once per tenant)
- Microsoft 365 admin center: allow Anthropic as a model provider for Copilot.
- Power Platform admin center: in the environment's Copilot settings, allow external models (Anthropic).

### 3. Custom connector (make.powerapps.com, default environment)
1. Custom connectors > New > **Create from blank**. Name: **Corvane Procure Tools v2** (names can't contain
   parentheses and must be under 30 characters). Turn on **Swagger editor**, replace everything with
   `connector.swagger.yaml` (HOST replaced by the MCP URL's hostname, title = the connector name), turn it off.
   Gotcha: "Import an OpenAPI file" imported nothing here (Definition tab empty), so paste instead.
2. Security: **OAuth 2.0**, identity provider **Azure Active Directory** (not Generic OAuth 2).
   - Client ID: `CONNECTOR_APP_ID`. Client secret: the value from step 1.2.
   - Authorization URL: `https://login.microsoftonline.com`. Tenant ID: your tenant.
   - Resource URL: `api://TOOLS_APP_ID` **and nothing else**. Pasting the scope into it too gives AADSTS500011
     ("resource principal ... was not found") when adding the tool.
   - Scope: `api://TOOLS_APP_ID/access_as_user`. **Enable on-behalf-of login: true**
3. Create connector. Copy the **Redirect URL** with its copy icon (copying by hand dropped a letter once), then in
   Cloud Shell: `bash infra/p2p/register-tools-app.sh dev "<redirect URL>"`. Each new connector has a new URL.
4. Skip the connector's Test tab: it shows "Operations (0)" for MCP connectors. The real test is step 4.3.
5. Lost the secret? `az ad app credential reset --id CONNECTOR_APP_ID --display-name copilot-studio-connector
   --end-date $(date -u -d '+90 days' +%F) --query password -o tsv` (replaces the old one).
6. If the connector page starts saying "You do not have permissions to edit this connector" and won't load, it
   can't be deleted either. Leave it and create a new one with a new name (v2, v3).

### 4. The agent (copilotstudio.microsoft.com)
1. Create > New agent > skip the chat setup. Name: **Procurement Q&A (Copilot Studio)**.
2. **Standard** harness (not the Microsoft Copilot harness, which always costs credits). Model: **Claude Opus
   4.8** (Sonnet 4.6 retires 2027-01-15; Copilot Studio models last about 6 months, so recheck the model list). Instructions: paste `instructions.md`.
3. Tools > Add a tool > **Model Context Protocol** > **Corvane Procure Tools v2**. Credentials:
   **end user** (each person signs in as themselves), never the maker's connection. Open the tool to see its 14
   tools; the first load can take 30+ seconds (server cold start).
4. Knowledge > SharePoint > `https://hillslab.sharepoint.com/sites/corvane-procurement-dev`.
5. Settings (Joel's agent rules: read-only, no files in or out):
   - Generative AI: generative orchestration on; **web search off**; **use general knowledge off**.
   - **File uploads off** (users can't attach files), and no file-creating tools.
   - Security > Authentication: **Authenticate with Microsoft**.
   - Content moderation: High.
6. The "No evaluation has been run" warning doesn't block publishing; the persona checks are the real test.
7. Publish. Channels > **Teams and Microsoft 365 Copilot**. There is no separate short-name field: Teams uses the
   agent name. Leave both Teams boxes unchecked (1:1 chat only). Availability options > **Manage sharing** >
   **Corvane P2P Users**, then **Show to my teammates and shared users** (not "everyone in my org"). Copy the link
   for the personas. Share the connector with the same group.

### 5. Spike check (before the full evals)
As yourself (SQL admin, sees no records by design) ask: "How much did we spend in 2026?" Expect "no records you
have access to". Then, as Lena and as Tom, ask the eight persona-check questions Claude sends. Pass = same numbers
as `infra/p2p/persona-check.py`, and Tom sees no purchasing records.

## Guardrails
- MCP server: kill switch `P2P_ENABLED=false`, 90-day dead-man switch, 200 tool calls per person per day.
- Copilot Studio usage is included for users with a Microsoft 365 Copilot license. Credits apply otherwise.
- Connector client secret: 90-day expiry. It is the only secret in this stack (the Azure side uses managed
  identities with federated credentials). Rotate: re-run step 1.2 after deleting the old one, update the connector.
