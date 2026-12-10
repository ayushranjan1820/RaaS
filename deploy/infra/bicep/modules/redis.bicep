// Azure Managed Redis: caches, rate limits and SSE streams. Non-critical by design (no work is lost
// if it is unavailable), so no persistence and a cache eviction policy.

param location string
param name string

@description('Azure Managed Redis SKU, e.g. Balanced_B0 (dev), Balanced_B1 (prod).')
param skuName string = 'Balanced_B0'

param tags object = {}

resource cluster 'Microsoft.Cache/redisEnterprise@2025-04-01' = {
  name: name
  location: location
  tags: tags
  sku: { name: skuName }
  properties: {
    minimumTlsVersion: '1.2'
  }
}

resource database 'Microsoft.Cache/redisEnterprise/databases@2025-04-01' = {
  parent: cluster
  name: 'default'
  properties: {
    clientProtocol: 'Encrypted'
    port: 10000
    clusteringPolicy: 'NoCluster'
    evictionPolicy: 'AllKeysLRU'
    // The app authenticates with an access key from Key Vault today; switch to 'Disabled' once
    // the Redis client uses Entra tokens.
    accessKeysAuthentication: 'Enabled'
  }
}

output id string = cluster.id
output hostName string = cluster.properties.hostName
