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

param storageName = 'stagentsprod001'
param keyVaultName = 'kv-agents-prod-01'

param createMonitoring = true
param createFoundry = true
param foundryAccountName = 'foundry-agents-prod-001'
param foundryLocation = 'eastus'                 // where gpt-4.1-mini quota exists today; check before the first run
param modelCapacityK = 50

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
