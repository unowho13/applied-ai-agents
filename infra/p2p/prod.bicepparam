// Procurement Q&A (Azure) prod. Object IDs, the admin sign-in name and budget emails come from the workflow (GitHub variables).
using 'main.bicep'

param env = 'prod'
param location = 'eastus2'
param tags = {
  workload: 'p2p-agent'
  env: 'prod'
  owner: 'Joel'
  costCenter: 'applied-ai-center'
  dataClassification: 'demo-fictional'
}

// Globally unique names carry the 1187 suffix used for prod in the agents stack.
param storageName = 'stp2pprod1187'
param mcpStorageName = 'stp2pmcpprod1187'
param keyVaultName = 'kv-p2p-prod-1187'
param sqlServerName = 'sql-p2p-prod-cus-1187'

// East US 2 refused new SQL servers (2026-12-16); Central US is in the subscription's allowed regions.
param sqlLocation = 'centralus'

param budgetStartDate = '2026-12-01'

// Supplied by infra-p2p.yml:
param adminObjectId = ''
param adminLogin = ''
param deployPrincipalId = ''
param budgetEmails = []
param deployMcp = false  // dev only for now (Joel 2026-12-18: P2P agents stay dev-only)
