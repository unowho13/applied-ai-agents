// The embedding model for search over the site's content (#91): turns a passage or a question into numbers, so search
// can match by meaning. Billed per token ($0.02 per million); no fixed cost.
// On its own on purpose: applying main.bicep replaces the Function app's settings, and this doesn't touch the app.

targetScope = 'resourceGroup'

param foundryAccountName string
param deploymentName string = 'text-embedding-3-small'
param modelName string = 'text-embedding-3-small'
param modelVersion string = '1'
@description('Thousands of tokens per minute. A full index is about 90K tokens; a question is about 20.')
param capacityK int = 100

resource foundry 'Microsoft.CognitiveServices/accounts@2025-06-01' existing = {
  name: foundryAccountName
}

resource embedding 'Microsoft.CognitiveServices/accounts/deployments@2025-06-01' = {
  parent: foundry
  name: deploymentName
  sku: { name: 'GlobalStandard', capacity: capacityK }
  properties: {
    model: { format: 'OpenAI', name: modelName, version: modelVersion }
  }
}

output deployment string = embedding.name
