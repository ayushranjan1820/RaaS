// Workload identities for the Helm chart's two ServiceAccounts, federated with the AKS OIDC issuer.

param location string
param prefix string

@description('AKS OIDC issuer URL (az aks show --query oidcIssuerProfile.issuerUrl).')
param aksOidcIssuerUrl string

@description('Kubernetes namespace of the Helm release.')
param namespace string

@description('Helm release name (ServiceAccounts are <release>-app and <release>-migrate).')
param releaseName string

param tags object = {}

var audiences = ['api://AzureADTokenExchange']

resource app 'Microsoft.ManagedIdentity/userAssignedIdentities@2024-11-30' = {
  name: 'id-${prefix}-app'
  location: location
  tags: tags
}

resource appFederation 'Microsoft.ManagedIdentity/userAssignedIdentities/federatedIdentityCredentials@2024-11-30' = {
  parent: app
  name: 'aks-${namespace}-app'
  properties: {
    issuer: aksOidcIssuerUrl
    subject: 'system:serviceaccount:${namespace}:${releaseName}-app'
    audiences: audiences
  }
}

resource migrate 'Microsoft.ManagedIdentity/userAssignedIdentities@2024-11-30' = {
  name: 'id-${prefix}-migrate'
  location: location
  tags: tags
}

resource migrateFederation 'Microsoft.ManagedIdentity/userAssignedIdentities/federatedIdentityCredentials@2024-11-30' = {
  parent: migrate
  name: 'aks-${namespace}-migrate'
  properties: {
    issuer: aksOidcIssuerUrl
    subject: 'system:serviceaccount:${namespace}:${releaseName}-migrate'
    audiences: audiences
  }
  // Federated credentials on one identity must be created one at a time.
  dependsOn: [appFederation]
}

output appPrincipalId string = app.properties.principalId
output appClientId string = app.properties.clientId
output migratePrincipalId string = migrate.properties.principalId
output migrateClientId string = migrate.properties.clientId
