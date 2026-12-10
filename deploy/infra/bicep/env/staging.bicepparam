using '../main.bicep'

// AKS_OIDC_ISSUER_URL: az aks show -g <rg> -n <cluster> --query oidcIssuerProfile.issuerUrl -o tsv
param environment = 'staging'
param aksOidcIssuerUrl = readEnvironmentVariable('AKS_OIDC_ISSUER_URL')
// Private endpoints: subnet + private DNS zones from the platform network (empty = public).
param privateEndpointSubnetId = readEnvironmentVariable('RAAS_PE_SUBNET_ID', '')

// Model names and versions must be offered in the OpenAI region
// (az cognitiveservices model list -l <region>); deployment names match deploy/litellm/config.yaml.
param openAiDeployments = [
  { name: 'chat-flagship', model: 'gpt-4.1', version: '2025-04-14', sku: 'GlobalStandard', capacity: 50 }
  { name: 'chat-mini', model: 'gpt-4.1-mini', version: '2025-04-14', sku: 'GlobalStandard', capacity: 100 }
  { name: 'text-embedding-3-large', model: 'text-embedding-3-large', version: '1', sku: 'GlobalStandard', capacity: 100 }
]
