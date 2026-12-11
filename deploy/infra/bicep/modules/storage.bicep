// Blob storage for uploads, parsed artifacts, embeddings (gzip JSONL), exports and the WORM audit
// archive. Entra-only access (no shared keys); browsers upload with user-delegation SAS.

param location string

@maxLength(24)
param name string

@allowed(['Standard_LRS', 'Standard_ZRS', 'Standard_GZRS'])
param skuName string = 'Standard_ZRS'

@description('Principal granted Storage Blob Data Contributor (the app identity).')
param dataContributorPrincipalId string

@description('Disable public network access (requires a private endpoint).')
param privateOnly bool

@description('Days that deleted blobs, versions and containers stay recoverable.')
param softDeleteDays int = 30

@description('Retention of the audit archive (time-based immutability, unlocked; lock it manually once agreed).')
param auditRetentionDays int = 365

@description('Defender for Storage malware scanning cap per month (GB).')
param malwareScanCapGBPerMonth int = 1000

param tags object = {}

var blobDataContributor = 'ba92f5b4-2d11-453d-a403-e96b0029c9fe'
// Per-document originals and derived artifacts (parsed JSON, embeddings JSONL) share one
// prefix in `documents` (tenants/<t>/documents/<d>/v<n>/...), so a purge is one prefix delete.
var containers = ['documents', 'exports']

resource account 'Microsoft.Storage/storageAccounts@2025-01-01' = {
  name: name
  location: location
  tags: tags
  sku: { name: skuName }
  kind: 'StorageV2'
  properties: {
    accessTier: 'Hot'
    minimumTlsVersion: 'TLS1_2'
    supportsHttpsTrafficOnly: true
    allowBlobPublicAccess: false
    allowSharedKeyAccess: false
    defaultToOAuthAuthentication: true
    publicNetworkAccess: privateOnly ? 'Disabled' : 'Enabled'
    networkAcls: {
      bypass: 'AzureServices'
      defaultAction: privateOnly ? 'Deny' : 'Allow'
    }
  }
}

resource blobService 'Microsoft.Storage/storageAccounts/blobServices@2025-01-01' = {
  parent: account
  name: 'default'
  properties: {
    isVersioningEnabled: true
    changeFeed: { enabled: true }
    deleteRetentionPolicy: { enabled: true, days: softDeleteDays }
    containerDeleteRetentionPolicy: { enabled: true, days: softDeleteDays }
  }
}

resource dataContainers 'Microsoft.Storage/storageAccounts/blobServices/containers@2025-01-01' = [
  for container in containers: {
    parent: blobService
    name: container
    properties: { publicAccess: 'None' }
  }
]

resource auditContainer 'Microsoft.Storage/storageAccounts/blobServices/containers@2025-01-01' = {
  parent: blobService
  name: 'audit'
  properties: { publicAccess: 'None' }
}

resource auditImmutability 'Microsoft.Storage/storageAccounts/blobServices/containers/immutabilityPolicies@2025-01-01' = {
  parent: auditContainer
  name: 'default'
  properties: {
    immutabilityPeriodSinceCreationInDays: auditRetentionDays
    allowProtectedAppendWrites: true
  }
}

resource contributorAssignment 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: account
  name: guid(account.id, dataContributorPrincipalId, blobDataContributor)
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', blobDataContributor)
    principalId: dataContributorPrincipalId
    principalType: 'ServicePrincipal'
  }
}

// Defender writes its verdict to the blob index tag `Malware Scanning scan result`, which the
// file-worker reads before parsing. Tag read is granted explicitly with a minimal custom role,
// so the check never depends on which tag operations a built-in data role happens to include.
resource tagReaderRole 'Microsoft.Authorization/roleDefinitions@2022-04-01' = {
  name: guid(resourceGroup().id, 'raas-blob-tag-reader')
  properties: {
    roleName: 'RaaS Blob Tag Reader (${resourceGroup().name})'
    description: 'Read blob index tags (Defender for Storage malware scan results).'
    type: 'CustomRole'
    assignableScopes: [resourceGroup().id]
    permissions: [
      {
        actions: []
        notActions: []
        dataActions: ['Microsoft.Storage/storageAccounts/blobServices/containers/blobs/tags/read']
        notDataActions: []
      }
    ]
  }
}

resource tagReaderAssignment 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: account
  name: guid(account.id, dataContributorPrincipalId, 'raas-blob-tag-reader')
  properties: {
    roleDefinitionId: tagReaderRole.id
    principalId: dataContributorPrincipalId
    principalType: 'ServicePrincipal'
  }
}

// Malware scanning on upload.
resource defender 'Microsoft.Security/defenderForStorageSettings@2025-01-01' = {
  scope: account
  name: 'current'
  properties: {
    isEnabled: true
    overrideSubscriptionLevelSettings: true
    malwareScanning: {
      onUpload: { isEnabled: true, capGBPerMonth: malwareScanCapGBPerMonth }
    }
    sensitiveDataDiscovery: { isEnabled: false }
  }
}

output id string = account.id
output name string = account.name
output blobEndpoint string = account.properties.primaryEndpoints.blob
