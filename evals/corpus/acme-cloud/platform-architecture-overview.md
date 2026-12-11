# Platform Architecture Overview

## Hosting

The Acme Cloud platform is hosted entirely on Microsoft Azure. Acme Cloud does not operate its own data centers; physical security of the facilities is the responsibility of Microsoft and is covered by Azure's own audit reports.

## Multi-tenancy

The platform is multi-tenant. Every database row carries a tenant identifier and row-level security in PostgreSQL ensures a session can only read the rows of its own tenant. Search indexes are filtered by tenant on every query.

## Network security

Production workloads run in a private virtual network. Only the web application firewall and load balancer are exposed to the internet, and the firewall applies the OWASP core rule set with DDoS protection enabled. Databases have no public endpoints.

## Containers

Services are packaged as container images, scanned for vulnerabilities in the build pipeline, and run on Azure Kubernetes Service with non-root users and read-only file systems.

## Secrets

Application secrets are stored in Azure Key Vault and delivered to workloads through managed identities. No secrets are stored in source code or container images.
