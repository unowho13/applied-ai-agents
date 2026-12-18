// Dev matches what was built by hand in the portal (2026-12-08..10), so a what-if shows no surprises.
// Object IDs, the budget emails and the Foundry role ID come from the workflow, not from this file.
using 'main.bicep'

param env = 'dev'
param location = 'eastus2'
param tags = {
  workload: 'agents'
  env: 'dev'
  owner: 'Joel'
  costCenter: 'applied-ai-center'
  dataClassification: 'public'
}

param storageName = 'stagentsdev003'
param planName = 'ASP-rgagentsdev-9985'          // portal-generated name; a Flex plan cannot be renamed
param functionAppName = 'func-agents-dev-eus2-001'
param deploymentContainerName = 'stagentsdev003'        // the container the portal actually created
param hostnameScope = 'TenantReuse'              // "secure unique hostname" was on at creation
param keyVaultName = 'kv-agents-dev-01'
param grantHostStorageRole = false             // portal granted Storage Blob Data Owner at creation
param grantMetricsRole = false                 // portal granted Monitoring Metrics Publisher at creation
param allowStorageKeys = true                    // turn off after the first deploy works with managed identity

param createMonitoring = false
param appInsightsName = 'appi-foundry-agents-dev-1187-4433'   // East US, created with the Foundry project

param createFoundry = false
param foundryAccountName = 'foundry-agents-dev-1187'
param foundryProjectName = 'proj-agents-dev'

// Dev: the platform answers any CORS preflight and the endpoint code checks the origin (exact site, every
// PR preview site, localhost). The platform's own wildcards did not match preview sites. Prod lists exact origins.
param corsOrigins = [
  '*'
]

// Procurement Q&A (Azure), the P2P Internal Azure Agent, Function app reuses this Foundry project's gpt-4.1-mini deployment
// (subscription quota is fully used). Principal ID = infra/p2p apply output functionPrincipalId.
param foundryConsumerIds = [
  '3ceb0e37-88de-4e19-9017-fc6cd3251e3d'   // func-p2p-dev-eus2-001
]

param budgetStartDate = '2026-12-01'

// Supplied by infra.yml from GitHub variables:
param adminObjectId = ''
param deployPrincipalId = ''
param foundryUserRoleId = ''
param budgetEmails = []
