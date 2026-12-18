// Infrastructure for one agents environment (dev or prod), deployed into one resource group.
// Everything an agent endpoint needs: storage, Flex Consumption Function app, Key Vault, monitoring,
// optionally the Foundry account + project + model deployment, role assignments and a budget.
// Secrets are never in here: the Turnstile secret is added to Key Vault by hand.
// Deployed by .github/workflows/infra.yml (what-if first, then apply after approval).

targetScope = 'resourceGroup'

@allowed(['dev', 'prod'])
param env string
param location string = resourceGroup().location
param tags object

// ---- Names (defaults follow type-workload-env-region-instance; dev overrides with what the portal created)
param storageName string
param planName string = 'asp-agents-${env}-eus2-001'
param functionAppName string = 'func-agents-${env}-eus2-001'
param keyVaultName string = 'kv-agents-${env}-01'
param deploymentContainerName string = 'app-package-${functionAppName}'

@description('"" for a plain hostname, or a reuse scope such as TenantReuse for the secure unique hostname. Cannot change after creation.')
param hostnameScope string = ''

@description('Storage key (shared key) access. Turn off once everything uses managed identity.')
param allowStorageKeys bool = false

// ---- Monitoring: create new, or reuse an existing App Insights in this resource group
param createMonitoring bool = true
param appInsightsName string = 'appi-agents-${env}-eus2-001'
param logWorkspaceName string = 'log-agents-${env}-eus2-001'
param logDailyCapGb string = '0.1'

// ---- Foundry: create new, or reuse an existing account + project in this resource group
param createFoundry bool = true
param foundryAccountName string
param foundryProjectName string = 'proj-agents-${env}'
param foundryLocation string = location
param modelDeploymentName string = 'gpt-4.1-mini'
param modelName string = 'gpt-4.1-mini'
param modelVersion string = '2025-04-14'
@description('Thousands of tokens per minute for the model deployment. Kept low on purpose: it is also a cost brake.')
param modelCapacityK int = 50

// ---- Function app
@description('False when the portal already granted these at creation (same principal/role/scope under a different ID).')
param grantHostStorageRole bool = true
param grantMetricsRole bool = true
param maxInstances int = 2
param instanceMemoryMB int = 512
param corsOrigins array

// ---- People and identities (object IDs come from GitHub variables, not from this repo)
@description('Object ID of the person who manages secrets (gets Key Vault Secrets Officer).')
param adminObjectId string
@description('Principal ID of an existing GitHub deploy identity. Ignored when createDeployIdentity is true.')
param deployPrincipalId string = ''
@description('Create the GitHub deploy identity (id-github-agents-<env>) and its federated credential here.')
param createDeployIdentity bool = false
@description('GitHub OIDC subject for the deploy identity, e.g. repo:owner@id/repo@id:environment:agents-prod')
param githubSubject string = ''
@description('Role definition ID of "Foundry User", looked up by name at deploy time.')
param foundryUserRoleId string
@description('Principal IDs from other stacks that may call this Foundry project (e.g. the P2P agent Function app of the Procurement Assistant). They reuse this model deployment because the subscription quota is fully used.')
param foundryConsumerIds array = []

// ---- Budget (notify only; the hard stops are in the endpoint code)
param budgetAmount int = 5
@description('First day of the month the budget starts, e.g. 2026-12-01. Cannot change after creation.')
param budgetStartDate string
param budgetEmails array

// Built-in role IDs (stable across tenants)
var roles = {
  storageBlobDataOwner: 'b7e6dc6d-f1e8-4753-8033-0f276bb0955b'
  storageBlobDataContributor: 'ba92f5b4-2d11-453d-a403-e96b0029c9fe'
  storageTableDataContributor: '0a9a7e1f-b9d0-4cc4-a60d-0319b160aaa3'
  keyVaultSecretsUser: '4633458b-17de-408a-b874-0445c86b69e6'
  keyVaultSecretsOfficer: 'b86a8fe4-44ce-4948-aee5-eccb2c155cd7'
  monitoringMetricsPublisher: '3913510d-42f4-4e42-8a64-420c390055eb'
  websiteContributor: 'de139f84-1756-47ae-9be6-808fbbe84772'
}

// ================= Storage =================
resource storage 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: storageName
  location: location
  tags: tags
  kind: 'StorageV2'
  sku: { name: 'Standard_LRS' }
  properties: {
    minimumTlsVersion: 'TLS1_2'
    allowBlobPublicAccess: false
    allowSharedKeyAccess: allowStorageKeys
    supportsHttpsTrafficOnly: true
    accessTier: 'Hot'
  }
}

resource blobService 'Microsoft.Storage/storageAccounts/blobServices@2023-05-01' = {
  parent: storage
  name: 'default'
  properties: {
    // Keep deleted blobs and containers for 7 days (the portal's default; a mistake stays recoverable).
    deleteRetentionPolicy: { enabled: true, days: 7, allowPermanentDelete: false }
    containerDeleteRetentionPolicy: { enabled: true, days: 7 }
  }
}

resource deploymentContainer 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = {
  parent: blobService
  name: deploymentContainerName
  properties: { publicAccess: 'None' }
}

// ================= Monitoring =================
resource logWorkspace 'Microsoft.OperationalInsights/workspaces@2023-09-01' = if (createMonitoring) {
  name: logWorkspaceName
  location: location
  tags: tags
  properties: {
    sku: { name: 'PerGB2018' }
    retentionInDays: 30
    workspaceCapping: { dailyQuotaGb: json(logDailyCapGb) }
  }
}

resource newAppInsights 'Microsoft.Insights/components@2020-02-02' = if (createMonitoring) {
  name: appInsightsName
  location: location
  tags: tags
  kind: 'web'
  properties: {
    Application_Type: 'web'
    WorkspaceResourceId: logWorkspace.id
    DisableLocalAuth: true
  }
}

resource existingAppInsights 'Microsoft.Insights/components@2020-02-02' existing = if (!createMonitoring) {
  name: appInsightsName
}

var appInsightsId = createMonitoring ? newAppInsights.id : existingAppInsights.id
var appInsightsConnection = createMonitoring ? newAppInsights!.properties.ConnectionString : existingAppInsights!.properties.ConnectionString

// ================= Key Vault =================
resource keyVault 'Microsoft.KeyVault/vaults@2023-07-01' = {
  name: keyVaultName
  location: location
  tags: tags
  properties: {
    tenantId: subscription().tenantId
    sku: { family: 'A', name: 'standard' }
    enableRbacAuthorization: true
    enableSoftDelete: true
    softDeleteRetentionInDays: 7
    publicNetworkAccess: 'Enabled'
  }
}

// ================= Foundry =================
resource newFoundry 'Microsoft.CognitiveServices/accounts@2025-06-01' = if (createFoundry) {
  name: foundryAccountName
  location: foundryLocation
  tags: tags
  kind: 'AIServices'
  sku: { name: 'S0' }
  identity: { type: 'SystemAssigned' }
  properties: {
    customSubDomainName: foundryAccountName
    allowProjectManagement: true
    disableLocalAuth: true
    publicNetworkAccess: 'Enabled'
  }
}

resource newProject 'Microsoft.CognitiveServices/accounts/projects@2025-06-01' = if (createFoundry) {
  parent: newFoundry
  name: foundryProjectName
  location: foundryLocation
  tags: tags
  identity: { type: 'SystemAssigned' }
  properties: {}
}

resource modelDeployment 'Microsoft.CognitiveServices/accounts/deployments@2025-06-01' = if (createFoundry) {
  parent: newFoundry
  name: modelDeploymentName
  // Foundry accepts one change at a time per account: creating the project and the
  // model deployment in parallel fails with RequestConflict, so run them in order.
  dependsOn: [newProject]
  sku: { name: 'GlobalStandard', capacity: modelCapacityK }
  properties: {
    model: { format: 'OpenAI', name: modelName, version: modelVersion }
    raiPolicyName: 'Microsoft.DefaultV2'
  }
}

resource existingFoundry 'Microsoft.CognitiveServices/accounts@2025-06-01' existing = if (!createFoundry) {
  name: foundryAccountName
}

var foundryId = createFoundry ? newFoundry.id : existingFoundry.id
var projectEndpoint = 'https://${foundryAccountName}.services.ai.azure.com/api/projects/${foundryProjectName}'

// ================= Function app (Flex Consumption) =================
resource plan 'Microsoft.Web/serverfarms@2024-04-01' = {
  name: planName
  location: location
  tags: tags
  kind: 'functionapp'
  sku: { tier: 'FlexConsumption', name: 'FC1' }
  properties: { reserved: true }
}

resource site 'Microsoft.Web/sites@2024-04-01' = {
  name: functionAppName
  location: location
  // The hidden-link tag is how the portal links the app to its App Insights.
  tags: union(tags, { 'hidden-link: /app-insights-resource-id': appInsightsId })
  kind: 'functionapp,linux'
  identity: { type: 'SystemAssigned' }
  properties: union({
    serverFarmId: plan.id
    httpsOnly: true
    siteConfig: {
      minTlsVersion: '1.2'
      ftpsState: 'Disabled'
      cors: { allowedOrigins: corsOrigins }
      // Platform settings only. deploy-chat.yml adds the app's own settings after this
      // (infra.yml re-runs it), because a Bicep deploy replaces the whole settings list.
      appSettings: [
        { name: 'AzureWebJobsStorage__accountName', value: storage.name }
        { name: 'APPLICATIONINSIGHTS_CONNECTION_STRING', value: appInsightsConnection }
        { name: 'APPLICATIONINSIGHTS_AUTHENTICATION_STRING', value: 'Authorization=AAD' }
      ]
    }
    functionAppConfig: {
      deployment: {
        storage: {
          type: 'blobContainer'
          value: '${storage.properties.primaryEndpoints.blob}${deploymentContainerName}'
          authentication: { type: 'SystemAssignedIdentity' }
        }
      }
      scaleAndConcurrency: { maximumInstanceCount: maxInstances, instanceMemoryMB: instanceMemoryMB }
      runtime: { name: 'python', version: '3.12' }
    }
  }, empty(hostnameScope) ? {} : { autoGeneratedDomainNameLabelScope: hostnameScope })
}

// ================= GitHub deploy identity (optional) =================
resource deployIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = if (createDeployIdentity) {
  name: 'id-github-agents-${env}'
  location: location
  tags: tags
}

resource deployFederation 'Microsoft.ManagedIdentity/userAssignedIdentities/federatedIdentityCredentials@2023-01-31' = if (createDeployIdentity) {
  parent: deployIdentity
  name: 'github-agents-${env}'
  properties: {
    issuer: 'https://token.actions.githubusercontent.com'
    subject: githubSubject
    audiences: ['api://AzureADTokenExchange']
  }
}

var deployerId = createDeployIdentity ? deployIdentity!.properties.principalId : deployPrincipalId
// Role assignment names must be known up front, so key them on the identity's name when Bicep creates it.
var deployerKey = createDeployIdentity ? 'id-github-agents-${env}' : deployPrincipalId

// ================= Role assignments =================
// Function app identity: host storage (blob), deployment package (blob), spend counters (table),
// Turnstile secret (Key Vault), telemetry (App Insights), calling the agent (Foundry).
resource fnBlobOwner 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (grantHostStorageRole) {
  scope: storage
  name: guid(storage.id, site.id, roles.storageBlobDataOwner)
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.storageBlobDataOwner)
    principalId: site.identity.principalId
    principalType: 'ServicePrincipal'
  }
}

resource fnTable 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: storage
  name: guid(storage.id, site.id, roles.storageTableDataContributor)
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.storageTableDataContributor)
    principalId: site.identity.principalId
    principalType: 'ServicePrincipal'
  }
}

resource fnSecrets 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: keyVault
  name: guid(keyVault.id, site.id, roles.keyVaultSecretsUser)
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.keyVaultSecretsUser)
    principalId: site.identity.principalId
    principalType: 'ServicePrincipal'
  }
}

resource fnMetricsNew 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (createMonitoring && grantMetricsRole) {
  scope: newAppInsights
  name: guid(appInsightsId, site.id, roles.monitoringMetricsPublisher)
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.monitoringMetricsPublisher)
    principalId: site.identity.principalId
    principalType: 'ServicePrincipal'
  }
}

resource fnMetricsExisting 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (!createMonitoring && grantMetricsRole) {
  scope: existingAppInsights
  name: guid(appInsightsId, site.id, roles.monitoringMetricsPublisher)
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.monitoringMetricsPublisher)
    principalId: site.identity.principalId
    principalType: 'ServicePrincipal'
  }
}

resource fnFoundryNew 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (createFoundry) {
  scope: newFoundry
  name: guid(foundryId, site.id, foundryUserRoleId)
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', foundryUserRoleId)
    principalId: site.identity.principalId
    principalType: 'ServicePrincipal'
  }
}

resource fnFoundryExisting 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (!createFoundry) {
  scope: existingFoundry
  name: guid(foundryId, site.id, foundryUserRoleId)
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', foundryUserRoleId)
    principalId: site.identity.principalId
    principalType: 'ServicePrincipal'
  }
}

// Other agents that reuse this Foundry project and model deployment (cross-resource-group, by principal ID).
resource consumerFoundryNew 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for id in foundryConsumerIds: if (createFoundry) {
  scope: newFoundry
  name: guid(foundryId, id, foundryUserRoleId)
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', foundryUserRoleId)
    principalId: id
    principalType: 'ServicePrincipal'
  }
}]

resource consumerFoundryExisting 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for id in foundryConsumerIds: if (!createFoundry) {
  scope: existingFoundry
  name: guid(foundryId, id, foundryUserRoleId)
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', foundryUserRoleId)
    principalId: id
    principalType: 'ServicePrincipal'
  }
}]

// GitHub deploy identity: deploy code to the Function app, publish agent versions in Foundry.
resource deployWebsite 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: site
  name: guid(site.id, deployerKey, roles.websiteContributor)
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.websiteContributor)
    principalId: deployerId
    principalType: 'ServicePrincipal'
  }
}

resource deployFoundryNew 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (createFoundry) {
  scope: newFoundry
  name: guid(foundryId, deployerKey, foundryUserRoleId)
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', foundryUserRoleId)
    principalId: deployerId
    principalType: 'ServicePrincipal'
  }
}

// The admin can open the prod Foundry project in the portal.
resource adminFoundryNew 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (createFoundry) {
  scope: newFoundry
  name: guid(foundryId, adminObjectId, foundryUserRoleId)
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', foundryUserRoleId)
    principalId: adminObjectId
    principalType: 'User'
  }
}

// The admin manages the Turnstile secret by hand.
resource adminSecrets 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: keyVault
  name: guid(keyVault.id, adminObjectId, roles.keyVaultSecretsOfficer)
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.keyVaultSecretsOfficer)
    principalId: adminObjectId
    principalType: 'User'
  }
}

// ================= Alerts (email only; Joel, 2026-12-13: observability for a production-grade agent) =================
// Two metric alerts on the agent's Application Insights, about $0.10 a month each. They notify; the hard stops
// (daily/monthly caps, kill switch, dead-man switch) live in the endpoint's code.
param alertFailedPer15Min int = 5
param alertRequestsPerHour int = 300

resource alertGroup 'Microsoft.Insights/actionGroups@2023-01-01' = {
  name: 'ag-agents-${env}'
  location: 'global'
  tags: tags
  properties: {
    groupShortName: 'agents${env}'
    enabled: true
    emailReceivers: [for (e, i) in budgetEmails: { name: 'email${i}', emailAddress: e, useCommonAlertSchema: true }]
  }
}

resource alertErrors 'Microsoft.Insights/metricAlerts@2018-03-01' = {
  name: 'alert-agents-${env}-errors'
  location: 'global'
  tags: tags
  properties: {
    description: 'Chat endpoint: more than ${alertFailedPer15Min} failed requests in 15 minutes. See agents/RUNBOOK.md.'
    severity: 2
    enabled: true
    scopes: [appInsightsId]
    evaluationFrequency: 'PT5M'
    windowSize: 'PT15M'
    criteria: {
      'odata.type': 'Microsoft.Azure.Monitor.SingleResourceMultipleMetricCriteria'
      allOf: [
        {
          name: 'failed'
          criterionType: 'StaticThresholdCriterion'
          metricNamespace: 'microsoft.insights/components'
          metricName: 'requests/failed'
          operator: 'GreaterThan'
          threshold: alertFailedPer15Min
          timeAggregation: 'Count'
        }
      ]
    }
    actions: [{ actionGroupId: alertGroup.id }]
  }
}

resource alertSpike 'Microsoft.Insights/metricAlerts@2018-03-01' = {
  name: 'alert-agents-${env}-traffic-spike'
  location: 'global'
  tags: tags
  properties: {
    description: 'Chat endpoint: more than ${alertRequestsPerHour} requests in an hour (possible abuse; the daily cap still limits cost). See agents/RUNBOOK.md.'
    severity: 3
    enabled: true
    scopes: [appInsightsId]
    evaluationFrequency: 'PT15M'
    windowSize: 'PT1H'
    criteria: {
      'odata.type': 'Microsoft.Azure.Monitor.SingleResourceMultipleMetricCriteria'
      allOf: [
        {
          name: 'requests'
          criterionType: 'StaticThresholdCriterion'
          metricNamespace: 'microsoft.insights/components'
          metricName: 'requests/count'
          operator: 'GreaterThan'
          threshold: alertRequestsPerHour
          timeAggregation: 'Count'
        }
      ]
    }
    actions: [{ actionGroupId: alertGroup.id }]
  }
}

// ================= Budget (alerts only) =================
resource budget 'Microsoft.Consumption/budgets@2023-11-01' = {
  name: 'budget-agents-${env}-${budgetAmount}usd'
  properties: {
    category: 'Cost'
    amount: budgetAmount
    timeGrain: 'Monthly'
    timePeriod: { startDate: budgetStartDate }
    notifications: {
      actual50: { enabled: true, operator: 'GreaterThanOrEqualTo', threshold: 50, thresholdType: 'Actual', contactEmails: budgetEmails }
      actual100: { enabled: true, operator: 'GreaterThanOrEqualTo', threshold: 100, thresholdType: 'Actual', contactEmails: budgetEmails }
      forecast100: { enabled: true, operator: 'GreaterThanOrEqualTo', threshold: 100, thresholdType: 'Forecasted', contactEmails: budgetEmails }
    }
  }
}

// Values agent.json needs.
output functionAppName string = site.name
output functionAppHost string = site.properties.defaultHostName
output keyVaultName string = keyVault.name
output storageAccountName string = storage.name
output projectEndpoint string = projectEndpoint
output deployClientId string = createDeployIdentity ? deployIdentity!.properties.clientId : ''
