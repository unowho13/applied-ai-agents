// Infrastructure for Procurement Q&A (Azure), the P2P Internal Azure Agent, in one environment (dev or prod).
// Own resource group (rg-p2p-<env>) so its budget, blast radius and deploy identity are separate from
// the site assistant. It REUSES the existing Foundry project and gpt-4.1-mini deployment in rg-agents-<env>:
// the subscription's gpt-4.1-mini quota (200K TPM) is fully used by the site assistant's dev + prod deployments.
// That cross-resource-group Foundry grant is made by the agents stack (infra/main.bicep, foundryConsumerIds).
//
// What is here: Function app (Flex) that hosts the Teams bot, a second Function app for the MCP tools server
// (Procurement Q&A (Copilot Studio) calls it; own storage + identity), (M365 Agents SDK), the bot's own identity
// (user-assigned managed identity: no bot secret), Azure Bot (F0, Teams channel), Azure SQL with Entra-only
// sign-in on the free offer (auto-pauses when the free monthly amount is used, so it never bills),
// Key Vault, monitoring with a daily ingestion cap, role assignments and a $5 budget.
//
// Not here, on purpose:
// - The Entra app registration the bot uses for sign-in and on-behalf-of (OBO) tokens to SQL and SharePoint.
//   Creating app registrations needs directory rights the GitHub identity must never have. Joel runs a script.
// - The bot's OAuth connection (added once the app registration exists).
// - SQL data, users and row-level security (loaded by a separate step, as the SQL Entra admin).
// Deployed by .github/workflows/infra-p2p.yml (what-if first, then apply after approval).

targetScope = 'resourceGroup'

@allowed(['dev', 'prod'])
param env string
param location string = resourceGroup().location
param tags object

param storageName string
param planName string = 'asp-p2p-${env}-eus2-001'
param functionAppName string = 'func-p2p-${env}-eus2-001'
param keyVaultName string
param botName string = 'bot-p2p-${env}'
param botIdentityName string = 'id-p2p-bot-${env}'
param sqlServerName string
@description('Region for Azure SQL. East US 2 was not accepting new SQL servers on 2026-12-16 (RegionDoesNotAllowProvisioning).')
param sqlLocation string = location
param sqlDatabaseName string = 'sqldb-p2p-${env}'
param logWorkspaceName string = 'log-p2p-${env}-eus2-001'
param appInsightsName string = 'appi-p2p-${env}-eus2-001'
param logDailyCapGb string = '0.1'
param maxInstances int = 2
param instanceMemoryMB int = 512

@description('Deploy the MCP tools server used by Procurement Q&A (Copilot Studio) and, later, any other agent.')
param deployMcp bool = true
param mcpStorageName string = ''
param mcpPlanName string = 'asp-p2p-mcp-${env}-eus2-001'
param mcpFunctionAppName string = 'func-p2p-mcp-${env}-eus2-001'
param toolsIdentityName string = 'id-p2p-tools-${env}'

@description('Entra object ID of the admin (Joel): SQL Entra admin, Key Vault secrets officer.')
param adminObjectId string
@description('Sign-in name shown as the SQL Entra admin, e.g. the admin UPN.')
param adminLogin string
@description('Principal ID of the GitHub identity that deploys the bot code. Empty skips the grant.')
param deployPrincipalId string = ''

param budgetAmount int = 5
@description('First day of the month the budget starts. Cannot change after creation.')
param budgetStartDate string
param budgetEmails array

var roles = {
  storageBlobDataOwner: 'b7e6dc6d-f1e8-4753-8033-0f276bb0955b'
  keyVaultSecretsUser: '4633458b-17de-408a-b874-0445c86b69e6'
  keyVaultSecretsOfficer: 'b86a8fe4-44ce-4948-aee5-eccb2c155cd7'
  monitoringMetricsPublisher: '3913510d-42f4-4e42-8a64-420c390055eb'
  websiteContributor: 'de139f84-1756-47ae-9be6-808fbbe84772'
}
var deploymentContainerName = 'app-package-${functionAppName}'

// ================= Storage (Function host + deployment package) =================
resource storage 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: storageName
  location: location
  tags: tags
  kind: 'StorageV2'
  sku: { name: 'Standard_LRS' }
  properties: {
    minimumTlsVersion: 'TLS1_2'
    allowBlobPublicAccess: false
    allowSharedKeyAccess: false
    supportsHttpsTrafficOnly: true
    accessTier: 'Hot'
  }
}

resource blobService 'Microsoft.Storage/storageAccounts/blobServices@2023-05-01' = {
  parent: storage
  name: 'default'
  properties: {
    deleteRetentionPolicy: { enabled: true, days: 7, allowPermanentDelete: false }
    containerDeleteRetentionPolicy: { enabled: true, days: 7 }
  }
}

resource deploymentContainer 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = {
  parent: blobService
  name: deploymentContainerName
  properties: { publicAccess: 'None' }
}

// ================= Monitoring (capped) =================
resource logWorkspace 'Microsoft.OperationalInsights/workspaces@2023-09-01' = {
  name: logWorkspaceName
  location: location
  tags: tags
  properties: {
    sku: { name: 'PerGB2018' }
    retentionInDays: 30
    workspaceCapping: { dailyQuotaGb: json(logDailyCapGb) }
  }
}

resource appInsights 'Microsoft.Insights/components@2020-02-02' = {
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

// ================= Bot identity (no secret) =================
// The bot authenticates to Azure Bot Service as this managed identity. Later, the sign-in app registration
// trusts it through a federated credential, so the OBO exchange needs no client secret either.
resource botIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: botIdentityName
  location: location
  tags: tags
}

// ================= Function app (Flex Consumption) hosting the bot =================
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
  tags: union(tags, { 'hidden-link: /app-insights-resource-id': appInsights.id })
  kind: 'functionapp,linux'
  identity: {
    type: 'SystemAssigned, UserAssigned'
    userAssignedIdentities: { '${botIdentity.id}': {} }
  }
  properties: {
    serverFarmId: plan.id
    httpsOnly: true
    autoGeneratedDomainNameLabelScope: 'TenantReuse'
    siteConfig: {
      minTlsVersion: '1.2'
      ftpsState: 'Disabled'
      // Platform settings only. The bot deploy workflow adds the app's own settings afterwards,
      // because a Bicep deploy replaces the whole settings list.
      appSettings: [
        { name: 'AzureWebJobsStorage__accountName', value: storage.name }
        { name: 'APPLICATIONINSIGHTS_CONNECTION_STRING', value: appInsights.properties.ConnectionString }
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
  }
}

// ================= Azure Bot (free tier, Teams channel only) =================
resource bot 'Microsoft.BotService/botServices@2022-09-15' = {
  name: botName
  location: 'global'
  tags: tags
  kind: 'azurebot'
  sku: { name: 'F0' }
  properties: {
    displayName: 'P2P Internal Azure Agent (${env})'
    endpoint: 'https://${site.properties.defaultHostName}/api/messages'
    msaAppType: 'UserAssignedMSI'
    msaAppId: botIdentity.properties.clientId
    msaAppTenantId: subscription().tenantId
    msaAppMSIResourceId: botIdentity.id
    disableLocalAuth: true
    publicNetworkAccess: 'Enabled'
  }
}

resource teamsChannel 'Microsoft.BotService/botServices/channels@2022-09-15' = {
  parent: bot
  name: 'MsTeamsChannel'
  location: 'global'
  properties: {
    channelName: 'MsTeamsChannel'
    properties: { isEnabled: true }
  }
}

// ================= Azure SQL (Entra-only, free offer) =================
// The bot connects AS THE SIGNED-IN USER (OBO token), so row-level security in the database decides
// what each person sees. No SQL passwords exist: Entra-only authentication.
resource sqlServer 'Microsoft.Sql/servers@2023-08-01' = {
  name: sqlServerName
  location: sqlLocation
  tags: tags
  properties: {
    minimalTlsVersion: '1.2'
    publicNetworkAccess: 'Enabled'
    administrators: {
      administratorType: 'ActiveDirectory'
      azureADOnlyAuthentication: true
      login: adminLogin
      sid: adminObjectId
      tenantId: subscription().tenantId
      principalType: 'User'
    }
  }
}

// Lets Azure services (the Flex Function app has no fixed outbound IP) reach the server.
// Sign-in is still Entra-only, and each user sees only what row-level security allows.
resource sqlAllowAzure 'Microsoft.Sql/servers/firewallRules@2023-08-01' = {
  parent: sqlServer
  name: 'AllowAllWindowsAzureIps'
  properties: { startIpAddress: '0.0.0.0', endIpAddress: '0.0.0.0' }
}

resource sqlDb 'Microsoft.Sql/servers/databases@2023-08-01' = {
  parent: sqlServer
  name: sqlDatabaseName
  location: sqlLocation
  tags: tags
  sku: { name: 'GP_S_Gen5', tier: 'GeneralPurpose', family: 'Gen5', capacity: 2 }
  properties: {
    useFreeLimit: true
    freeLimitExhaustionBehavior: 'AutoPause'   // never bills: pauses until next month instead
    autoPauseDelay: 60
    minCapacity: json('0.5')
    maxSizeBytes: 34359738368                  // 32 GB, the free offer's limit
    requestedBackupStorageRedundancy: 'Local'
    zoneRedundant: false
  }
}

// ================= Role assignments =================
resource fnBlobOwner 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: storage
  name: guid(storage.id, site.id, roles.storageBlobDataOwner)
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.storageBlobDataOwner)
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

resource fnMetrics 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: appInsights
  name: guid(appInsights.id, site.id, roles.monitoringMetricsPublisher)
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.monitoringMetricsPublisher)
    principalId: site.identity.principalId
    principalType: 'ServicePrincipal'
  }
}

resource adminSecrets 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: keyVault
  name: guid(keyVault.id, adminObjectId, roles.keyVaultSecretsOfficer)
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.keyVaultSecretsOfficer)
    principalId: adminObjectId
    principalType: 'User'
  }
}

resource deployWebsite 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (!empty(deployPrincipalId)) {
  scope: site
  name: guid(site.id, deployPrincipalId, roles.websiteContributor)
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.websiteContributor)
    principalId: deployPrincipalId
    principalType: 'ServicePrincipal'
  }
}

// ================= MCP tools server (portable agent core) =================
// The same fixed, read-only tools as the Teams bot, served over MCP so Copilot Studio (and later other
// platforms) can call them AS THE SIGNED-IN USER. Its own Function app, storage and identity: nothing here can
// read the bot's state or settings. The tools identity has NO Azure data roles beyond its own usage counters:
// it only stands in for a client secret (federated credential on the "p2p-tools-<env>" app registration),
// and every SQL/SharePoint call uses the user's on-behalf-of token.
var mcpDeploymentContainerName = 'app-package-${mcpFunctionAppName}'

resource toolsIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = if (deployMcp) {
  name: toolsIdentityName
  location: location
  tags: tags
}

resource mcpStorage 'Microsoft.Storage/storageAccounts@2023-05-01' = if (deployMcp) {
  name: mcpStorageName
  location: location
  tags: tags
  kind: 'StorageV2'
  sku: { name: 'Standard_LRS' }
  properties: {
    minimumTlsVersion: 'TLS1_2'
    allowBlobPublicAccess: false
    allowSharedKeyAccess: false
    supportsHttpsTrafficOnly: true
    accessTier: 'Hot'
  }
}

resource mcpBlobService 'Microsoft.Storage/storageAccounts/blobServices@2023-05-01' = if (deployMcp) {
  parent: mcpStorage
  name: 'default'
  properties: {
    deleteRetentionPolicy: { enabled: true, days: 7, allowPermanentDelete: false }
    containerDeleteRetentionPolicy: { enabled: true, days: 7 }
  }
}

resource mcpDeploymentContainer 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = if (deployMcp) {
  parent: mcpBlobService
  name: mcpDeploymentContainerName
  properties: { publicAccess: 'None' }
}

resource mcpUsageContainer 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = if (deployMcp) {
  parent: mcpBlobService
  name: 'p2p-mcp-usage'
  properties: { publicAccess: 'None' }
}

resource mcpPlan 'Microsoft.Web/serverfarms@2024-04-01' = if (deployMcp) {
  name: mcpPlanName
  location: location
  tags: tags
  kind: 'functionapp'
  sku: { tier: 'FlexConsumption', name: 'FC1' }
  properties: { reserved: true }
}

resource mcpSite 'Microsoft.Web/sites@2024-04-01' = if (deployMcp) {
  name: mcpFunctionAppName
  location: location
  tags: union(tags, { 'hidden-link: /app-insights-resource-id': appInsights.id })
  kind: 'functionapp,linux'
  identity: {
    type: 'SystemAssigned, UserAssigned'
    userAssignedIdentities: { '${toolsIdentity.id}': {} }
  }
  properties: {
    serverFarmId: mcpPlan.id
    httpsOnly: true
    autoGeneratedDomainNameLabelScope: 'TenantReuse'
    siteConfig: {
      minTlsVersion: '1.2'
      ftpsState: 'Disabled'
      // Platform settings only; deploy-p2p-mcp.yml adds the app's own settings (a Bicep apply replaces them,
      // so redeploy the MCP server after every infra apply).
      appSettings: [
        { name: 'AzureWebJobsStorage__accountName', value: mcpStorage.name }
        { name: 'APPLICATIONINSIGHTS_CONNECTION_STRING', value: appInsights.properties.ConnectionString }
        { name: 'APPLICATIONINSIGHTS_AUTHENTICATION_STRING', value: 'Authorization=AAD' }
      ]
    }
    functionAppConfig: {
      deployment: {
        storage: {
          type: 'blobContainer'
          value: '${mcpStorage!.properties.primaryEndpoints.blob}${mcpDeploymentContainerName}'
          authentication: { type: 'SystemAssignedIdentity' }
        }
      }
      scaleAndConcurrency: { maximumInstanceCount: maxInstances, instanceMemoryMB: instanceMemoryMB }
      runtime: { name: 'python', version: '3.12' }
    }
  }
}

resource mcpHostStorage 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (deployMcp) {
  scope: mcpStorage
  name: guid(mcpStorage.id, mcpSite.id, roles.storageBlobDataOwner)
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.storageBlobDataOwner)
    principalId: mcpSite!.identity.principalId
    principalType: 'ServicePrincipal'
  }
}

// Usage counters only (per-person daily cap), scoped to that one container. Blob Data Owner because the deploy
// identity may only grant the roles its RBAC Administrator condition allows (see README); at container scope it
// can't reach anything else.
resource toolsUsage 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (deployMcp) {
  scope: mcpUsageContainer
  name: guid(mcpUsageContainer.id, toolsIdentity.id, roles.storageBlobDataOwner)
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.storageBlobDataOwner)
    principalId: toolsIdentity!.properties.principalId
    principalType: 'ServicePrincipal'
  }
}

resource mcpMetrics 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (deployMcp) {
  scope: appInsights
  name: guid(appInsights.id, mcpSite.id, roles.monitoringMetricsPublisher)
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.monitoringMetricsPublisher)
    principalId: mcpSite!.identity.principalId
    principalType: 'ServicePrincipal'
  }
}

resource mcpDeployWebsite 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (deployMcp && !empty(deployPrincipalId)) {
  scope: mcpSite
  name: guid(mcpSite.id, deployPrincipalId, roles.websiteContributor)
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.websiteContributor)
    principalId: deployPrincipalId
    principalType: 'ServicePrincipal'
  }
}

// ================= Budget (alerts only; the hard stops live in the bot's code) =================
resource budget 'Microsoft.Consumption/budgets@2023-11-01' = {
  name: 'budget-p2p-${env}-${budgetAmount}usd'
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

output functionAppName string = site.name
output functionAppHost string = site.properties.defaultHostName
output functionPrincipalId string = site.identity.principalId
output botIdentityClientId string = botIdentity.properties.clientId
output botIdentityPrincipalId string = botIdentity.properties.principalId
output sqlServerFqdn string = sqlServer.properties.fullyQualifiedDomainName
output sqlDatabaseName string = sqlDb.name
output keyVaultName string = keyVault.name
output mcpFunctionAppName string = deployMcp ? mcpSite.name : ''
output mcpFunctionAppHost string = deployMcp ? mcpSite!.properties.defaultHostName : ''
output toolsIdentityClientId string = deployMcp ? toolsIdentity!.properties.clientId : ''
output toolsIdentityPrincipalId string = deployMcp ? toolsIdentity!.properties.principalId : ''
output mcpUsageBlobEndpoint string = deployMcp ? mcpStorage!.properties.primaryEndpoints.blob : ''
