# Cryptography and Key Management Standard

## Encryption at rest

All customer data at rest, including databases, object storage and backups, is encrypted with AES-256. Encryption keys are stored in a managed hardware-backed key vault and never leave it in plaintext.

## Encryption in transit

Data in transit over public networks is encrypted with TLS 1.2 or higher, and TLS 1.3 is preferred. TLS 1.0, TLS 1.1 and all SSL versions are disabled on every public endpoint. HTTP Strict Transport Security (HSTS) is enforced on all web domains, and internal service-to-service traffic uses mutual TLS.

## Key management

Data encryption keys are wrapped by key encryption keys held in the key vault. Key encryption keys are rotated every 12 months, and immediately if a key is suspected to be compromised. Access to key management operations is limited to the platform security team and every operation is logged.

## Customer-managed keys

Customers on the Enterprise plan can bring their own key (BYOK) from their own Azure Key Vault. Revoking the customer-managed key makes the customer's data unreadable within 15 minutes.

## Approved algorithms

Approved algorithms are AES-256-GCM for symmetric encryption, RSA-3072 or ECDSA P-256 for signatures, and SHA-256 or stronger for hashing. MD5, SHA-1, DES and RC4 are prohibited. User passwords for the console are hashed with Argon2id.

## Certificates

Public TLS certificates are issued by a public certificate authority and renewed automatically 30 days before expiry. Certificate inventory is monitored and an alert fires 14 days before any certificate expires.
