@description('Azure region.')
param location string

@description('Resource name prefix, e.g. raas-dev.')
param prefix string

@description('Log retention in days.')
@minValue(30)
param retentionInDays int = 30

@description('Runtime Key Vault that receives the App Insights connection string as a secret.')
param keyVaultName string

param tags object = {}

resource workspace 'Microsoft.OperationalInsights/workspaces@2025-02-01' = {
  name: 'log-${prefix}'
  location: location
  tags: tags
  properties: {
    sku: { name: 'PerGB2018' }
    retentionInDays: retentionInDays
    features: { enableLogAccessUsingOnlyResourcePermissions: true }
  }
}

resource appInsights 'Microsoft.Insights/components@2020-02-02' = {
  name: 'appi-${prefix}'
  location: location
  tags: tags
  kind: 'web'
  properties: {
    Application_Type: 'web'
    WorkspaceResourceId: workspace.id
    // Traces are sampled at 10 % in the OTel SDK; ingestion stays uncapped here.
    IngestionMode: 'LogAnalytics'
    DisableLocalAuth: true
  }
}

// Stored as a secret (not a deployment output) so it never appears in deployment history.
resource runtimeVault 'Microsoft.KeyVault/vaults@2024-11-01' existing = {
  name: keyVaultName
}

resource connectionStringSecret 'Microsoft.KeyVault/vaults/secrets@2024-11-01' = {
  parent: runtimeVault
  name: 'raas-appinsights-connection-string'
  properties: { value: appInsights.properties.ConnectionString, contentType: 'text/plain' }
}

output workspaceId string = workspace.id
output appInsightsName string = appInsights.name
