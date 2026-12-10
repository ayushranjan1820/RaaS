// Azure OpenAI account and the deployments LiteLLM routes to (names match deploy/litellm/config.yaml).

param location string
param name string

@description('Model deployments: name (deployment), model, version, sku (e.g. GlobalStandard), capacity (thousands of TPM).')
param deployments array

@description('Principals granted Cognitive Services OpenAI User.')
param userPrincipalIds array = []

@description('Entra-only auth. Keep false while LiteLLM authenticates with an API key.')
param disableLocalAuth bool = false

@description('Disable public network access (requires a private endpoint).')
param privateOnly bool

param tags object = {}

var openAiUser = '5e0bd9bd-7b93-4f28-af87-19fc36ad61bd'

resource account 'Microsoft.CognitiveServices/accounts@2025-06-01' = {
  name: name
  location: location
  tags: tags
  kind: 'OpenAI'
  sku: { name: 'S0' }
  properties: {
    customSubDomainName: name
    disableLocalAuth: disableLocalAuth
    publicNetworkAccess: privateOnly ? 'Disabled' : 'Enabled'
    networkAcls: { defaultAction: privateOnly ? 'Deny' : 'Allow' }
  }
}

// Deployments on one account must be created sequentially.
@batchSize(1)
resource modelDeployments 'Microsoft.CognitiveServices/accounts/deployments@2025-06-01' = [
  for d in deployments: {
    parent: account
    name: d.name
    sku: { name: d.sku, capacity: d.capacity }
    properties: {
      model: { format: 'OpenAI', name: d.model, version: d.version }
      versionUpgradeOption: 'NoAutoUpgrade'
    }
  }
]

resource userAssignments 'Microsoft.Authorization/roleAssignments@2022-04-01' = [
  for principalId in userPrincipalIds: {
    scope: account
    name: guid(account.id, principalId, openAiUser)
    properties: {
      roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', openAiUser)
      principalId: principalId
      principalType: 'ServicePrincipal'
    }
  }
]

output id string = account.id
output endpoint string = account.properties.endpoint
