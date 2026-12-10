// New Azure resources for one RaaS environment (AKS, ACR, Postgres and Qdrant already exist).
//
//   az deployment group create -g <rg> -f deploy/infra/bicep/main.bicep \
//     -p deploy/infra/bicep/env/dev.bicepparam
//
// The outputs feed the Azure DevOps variable group of the environment (see cd.yml).

targetScope = 'resourceGroup'

@allowed(['dev', 'staging', 'prod'])
param environment string

param location string = resourceGroup().location

@description('Short product prefix used in resource names.')
@maxLength(6)
param namePrefix string = 'raas'

@description('AKS OIDC issuer URL for workload identity federation.')
param aksOidcIssuerUrl string

@description('Kubernetes namespace and Helm release the identities are federated with.')
param namespace string = 'raas-${environment}'
param releaseName string = 'raas'

@description('Subnet for private endpoints. Empty: public endpoints with Entra-only auth (dev).')
param privateEndpointSubnetId string = ''

@description('Private DNS zone ids by sub-resource: blob, vault, redisEnterprise, account.')
param privateDnsZoneIds object = {}

param storageSku string = environment == 'prod' ? 'Standard_ZRS' : 'Standard_LRS'
param redisSku string = environment == 'prod' ? 'Balanced_B1' : 'Balanced_B0'
param logRetentionDays int = environment == 'prod' ? 90 : 30

@description('Azure OpenAI region (model availability differs by region).')
param openAiLocation string = location

@description('Azure OpenAI deployments: name, model, version, sku, capacity.')
param openAiDeployments array

param tags object = {}

var prefix = '${namePrefix}-${environment}'
var suffix = take(uniqueString(resourceGroup().id), 6)
var privateOnly = !empty(privateEndpointSubnetId)
var allTags = union({ application: 'raas', environment: environment }, tags)

// Globally unique names (Key Vault and storage are limited to 24 characters).
var names = {
  runtimeVault: take('kv-${prefix}-${suffix}', 24)
  migratorVault: take('kvm-${prefix}-${suffix}', 24)
  storage: take('st${replace(prefix, '-', '')}${uniqueString(resourceGroup().id)}', 24)
  redis: 'redis-${prefix}-${suffix}'
  openai: 'oai-${prefix}-${suffix}'
}

module identities 'modules/identity.bicep' = {
  name: 'identities'
  params: {
    location: location
    prefix: prefix
    aksOidcIssuerUrl: aksOidcIssuerUrl
    namespace: namespace
    releaseName: releaseName
    tags: allTags
  }
}

module runtimeVault 'modules/keyvault.bicep' = {
  name: 'keyvault-runtime'
  params: {
    location: location
    name: names.runtimeVault
    readerPrincipalId: identities.outputs.appPrincipalId
    privateOnly: privateOnly
    tags: allTags
  }
}

module migratorVault 'modules/keyvault.bicep' = {
  name: 'keyvault-migrator'
  params: {
    location: location
    name: names.migratorVault
    readerPrincipalId: identities.outputs.migratePrincipalId
    privateOnly: privateOnly
    tags: allTags
  }
}

module monitoring 'modules/monitoring.bicep' = {
  name: 'monitoring'
  params: {
    location: location
    prefix: prefix
    retentionInDays: logRetentionDays
    keyVaultName: runtimeVault.outputs.name
    tags: allTags
  }
}

module storage 'modules/storage.bicep' = {
  name: 'storage'
  params: {
    location: location
    name: names.storage
    skuName: storageSku
    dataContributorPrincipalId: identities.outputs.appPrincipalId
    privateOnly: privateOnly
    tags: allTags
  }
}

module redis 'modules/redis.bicep' = {
  name: 'redis'
  params: {
    location: location
    name: names.redis
    skuName: redisSku
    tags: allTags
  }
}

module openai 'modules/openai.bicep' = {
  name: 'openai'
  params: {
    location: openAiLocation
    name: names.openai
    deployments: openAiDeployments
    userPrincipalIds: [identities.outputs.appPrincipalId]
    privateOnly: privateOnly
    tags: allTags
  }
}

var endpoints = [
  { name: 'blob', target: resourceId('Microsoft.Storage/storageAccounts', names.storage), groupId: 'blob' }
  { name: 'kv', target: resourceId('Microsoft.KeyVault/vaults', names.runtimeVault), groupId: 'vault' }
  { name: 'kvm', target: resourceId('Microsoft.KeyVault/vaults', names.migratorVault), groupId: 'vault' }
  { name: 'redis', target: resourceId('Microsoft.Cache/redisEnterprise', names.redis), groupId: 'redisEnterprise' }
  { name: 'oai', target: resourceId('Microsoft.CognitiveServices/accounts', names.openai), groupId: 'account' }
]

module privateEndpoints 'modules/private-endpoint.bicep' = [
  for ep in endpoints: if (privateOnly) {
    name: 'pe-${ep.name}'
    params: {
      location: location
      name: 'pe-${prefix}-${ep.name}'
      subnetId: privateEndpointSubnetId
      targetResourceId: ep.target
      groupId: ep.groupId
      privateDnsZoneId: privateDnsZoneIds[?ep.groupId] ?? ''
      tags: allTags
    }
    dependsOn: [storage, runtimeVault, migratorVault, redis, openai]
  }
]

// Values for the Azure DevOps variable group of this environment (none of them are secrets).
output tenantId string = subscription().tenantId
output keyVaultName string = runtimeVault.outputs.name
output migrateKeyVaultName string = migratorVault.outputs.name
output appIdentityClientId string = identities.outputs.appClientId
output migrateIdentityClientId string = identities.outputs.migrateClientId
output storageAccountName string = storage.outputs.name
output blobEndpoint string = storage.outputs.blobEndpoint
output redisHostName string = redis.outputs.hostName
output openAiEndpoint string = openai.outputs.endpoint
output logAnalyticsWorkspaceId string = monitoring.outputs.workspaceId
