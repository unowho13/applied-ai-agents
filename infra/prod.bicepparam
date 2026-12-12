// Prod: everything new, plain names. Separate subscription recommended (model quota pools per subscription).
using 'main.bicep'

param env = 'prod'
param location = 'eastus2'
param tags = {
  workload: 'agents'
  env: 'prod'
  owner: 'Joel'
  costCenter: 'applied-ai-center'
  dataClassification: 'public'
}

// Storage, Key Vault and Foundry names are global across all of Azure; stagentsprod001 was already taken.
param storageName = 'stagentsprod1187'
param keyVaultName = 'kv-agents-prod-1187'

param createMonitoring = true
param createFoundry = true
param foundryAccountName = 'foundry-agents-prod-1187'
param foundryLocation = 'eastus'                 // where gpt-4.1-mini quota exists today; check before the first run
param modelCapacityK = 100              // raised 2026-12-12: ~38K tokens a question needs it (East US quota 200K: dev 100K + prod 100K)

param createDeployIdentity = true
param githubSubject = 'repo:unowho13@140517745/applied-ai-agents@1491139507:environment:agents-prod'

param corsOrigins = [
  'https://applied-ai-center.com'
]

param budgetAmount = 5
param budgetStartDate = '2027-01-01'

// Supplied by infra.yml from GitHub variables:
param adminObjectId = ''
param foundryUserRoleId = ''
param budgetEmails = []
