// Private endpoint + DNS zone group for one sub-resource (blob, vault, redisEnterprise, account).

param location string
param name string

@description('Subnet for private endpoints.')
param subnetId string

@description('Resource the endpoint connects to.')
param targetResourceId string

@description('Private link sub-resource, e.g. blob, vault, redisEnterprise, account.')
param groupId string

@description('Private DNS zone for the sub-resource (empty: manage DNS elsewhere).')
param privateDnsZoneId string = ''

param tags object = {}

resource endpoint 'Microsoft.Network/privateEndpoints@2024-05-01' = {
  name: name
  location: location
  tags: tags
  properties: {
    subnet: { id: subnetId }
    privateLinkServiceConnections: [
      {
        name: name
        properties: {
          privateLinkServiceId: targetResourceId
          groupIds: [groupId]
        }
      }
    ]
  }
}

resource dnsGroup 'Microsoft.Network/privateEndpoints/privateDnsZoneGroups@2024-05-01' = if (!empty(privateDnsZoneId)) {
  parent: endpoint
  name: 'default'
  properties: {
    privateDnsZoneConfigs: [
      {
        name: groupId
        properties: { privateDnsZoneId: privateDnsZoneId }
      }
    ]
  }
}
