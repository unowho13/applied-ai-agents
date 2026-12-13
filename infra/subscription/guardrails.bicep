// Subscription-wide cost guardrails (hardening item #2 and #3).
// Deployed BY HAND by the subscription Owner from Cloud Shell, never by CI:
// the GitHub identities stay limited to one resource group on purpose.
//   az deployment sub what-if --location eastus2 --template-file guardrails.bicep --parameters budgetEmails='["you@example.com"]'
//   az deployment sub create  --location eastus2 --template-file guardrails.bicep --parameters budgetEmails='["you@example.com"]'
// Limits: these stop mistakes and any identity below Owner. Anyone signed in
// as the Owner can delete them, so MFA on that account is the real control.
targetScope = 'subscription'

@description('Emails for the subscription budget alerts.')
param budgetEmails array

@description('Monthly alert level in USD for the WHOLE subscription. Alerts only; nothing is stopped.')
param monthlyBudget int = 25

@description('First day of the current month, yyyy-MM-01. Cannot change after creation.')
param budgetStartDate string = '2026-12-01'

@description('Regions resources may be created in. "global" resources are always allowed by the built-in policy.')
param allowedLocations array = [
  'eastus'
  'eastus2'
  'centralus'
]

@description('Big-ticket or crypto-mining-friendly resource types nobody here uses. Remove one from this list (and redeploy) to use it.')
param blockedResourceTypes array = [
  'Microsoft.Compute/virtualMachines'
  'Microsoft.Compute/virtualMachineScaleSets'
  'Microsoft.Compute/dedicatedHosts'
  'Microsoft.Compute/hostGroups'
  'Microsoft.ContainerService/managedClusters'
  'Microsoft.ContainerInstance/containerGroups'
  'Microsoft.Batch/batchAccounts'
  'Microsoft.MachineLearningServices/workspaces'
  'Microsoft.Databricks/workspaces'
  'Microsoft.Synapse/workspaces'
  'Microsoft.HDInsight/clusters'
  'Microsoft.Kusto/clusters'
  'Microsoft.Fabric/capacities'
  'Microsoft.PowerBIDedicated/capacities'
  'Microsoft.Sql/managedInstances'
  'Microsoft.Cache/redisEnterprise'
  'Microsoft.AVS/privateClouds'
  'Microsoft.Network/azureFirewalls'
  'Microsoft.Network/ddosProtectionPlans'
  'Microsoft.Network/virtualNetworkGateways'
  'Microsoft.Network/expressRouteCircuits'
  'Microsoft.Network/applicationGateways'
  'Microsoft.Network/bastionHosts'
]

// Built-in policy definitions (IDs are the same in every tenant).
var allowedLocationsDef = '/providers/Microsoft.Authorization/policyDefinitions/e56962a6-4747-49cd-b67b-bf8b01975c4c'
var allowedRgLocationsDef = '/providers/Microsoft.Authorization/policyDefinitions/e765b5de-1225-4ba3-bd56-1ac6695af988'
var notAllowedTypesDef = '/providers/Microsoft.Authorization/policyDefinitions/6c112d4e-5bc7-47ae-a041-ea2d9dccd749'

resource budget 'Microsoft.Consumption/budgets@2023-11-01' = {
  name: 'budget-subscription-${monthlyBudget}usd'
  properties: {
    category: 'Cost'
    amount: monthlyBudget
    timeGrain: 'Monthly'
    timePeriod: { startDate: budgetStartDate }
    notifications: {
      actual50: { enabled: true, operator: 'GreaterThanOrEqualTo', threshold: 50, thresholdType: 'Actual', contactEmails: budgetEmails }
      actual100: { enabled: true, operator: 'GreaterThanOrEqualTo', threshold: 100, thresholdType: 'Actual', contactEmails: budgetEmails }
      forecast100: { enabled: true, operator: 'GreaterThanOrEqualTo', threshold: 100, thresholdType: 'Forecasted', contactEmails: budgetEmails }
    }
  }
}

resource allowedLocationsPolicy 'Microsoft.Authorization/policyAssignments@2024-04-01' = {
  name: 'guardrail-allowed-locations'
  properties: {
    displayName: 'Guardrail: allowed regions for resources'
    policyDefinitionId: allowedLocationsDef
    parameters: { listOfAllowedLocations: { value: allowedLocations } }
    nonComplianceMessages: [ { message: 'Region not allowed. Edit allowedLocations in infra/subscription/guardrails.bicep.' } ]
  }
}

resource allowedRgLocationsPolicy 'Microsoft.Authorization/policyAssignments@2024-04-01' = {
  name: 'guardrail-allowed-rg-locations'
  properties: {
    displayName: 'Guardrail: allowed regions for resource groups'
    policyDefinitionId: allowedRgLocationsDef
    parameters: { listOfAllowedLocations: { value: allowedLocations } }
    nonComplianceMessages: [ { message: 'Region not allowed. Edit allowedLocations in infra/subscription/guardrails.bicep.' } ]
  }
}

resource blockedTypesPolicy 'Microsoft.Authorization/policyAssignments@2024-04-01' = {
  name: 'guardrail-blocked-types'
  properties: {
    displayName: 'Guardrail: block expensive resource types'
    policyDefinitionId: notAllowedTypesDef
    parameters: { listOfResourceTypesNotAllowed: { value: blockedResourceTypes } }
    nonComplianceMessages: [ { message: 'Resource type blocked by cost guardrail. Edit blockedResourceTypes in infra/subscription/guardrails.bicep.' } ]
  }
}

output budgetName string = budget.name
output policyAssignments array = [ allowedLocationsPolicy.name, allowedRgLocationsPolicy.name, blockedTypesPolicy.name ]
