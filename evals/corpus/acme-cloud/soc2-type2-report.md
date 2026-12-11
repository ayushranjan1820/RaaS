# SOC 2 Type II Report — Acme Cloud Platform

## Independent service auditor's report

We have examined the description of the Acme Cloud Platform system and the suitability of the design and operating effectiveness of controls for the period April 1, 2025 to March 31, 2026, based on the Trust Services Criteria for Security, Availability and Confidentiality. In our opinion, in all material respects, the controls were suitably designed and operated effectively. This is an unqualified opinion.

## Complementary user entity controls

Customers are responsible for managing their own user accounts in the console, enforcing MFA for their users, and reviewing the access of their own administrators.

## Section 4: Tests of controls

| Control | Description | Test performed | Result |
| --- | --- | --- | --- |
| CC6.1 | Production access requires SSO and phishing-resistant MFA. | Inspected identity provider configuration and a sample of 25 production logins. | No exceptions noted. |
| CC6.2 | Access for leavers is revoked within one business day of termination. | Compared HR termination records with deprovisioning tickets for 40 leavers. | Exception noted: 2 of 40 accounts were revoked after three business days. |
| CC6.3 | Privileged access is reviewed quarterly by system owners. | Inspected evidence for all four quarterly reviews. | No exceptions noted. |
| CC7.1 | Vulnerability scans run weekly and critical findings are fixed within 7 days. | Inspected scan reports and a sample of 15 critical findings. | No exceptions noted. |
| CC7.2 | Security events are forwarded to the SIEM and triaged within 30 minutes. | Inspected alert routing rules and 25 triaged alerts. | No exceptions noted. |
| CC8.1 | Changes are peer reviewed and deployed through the CI/CD pipeline. | Inspected a sample of 40 production changes. | No exceptions noted. |
| A1.2 | Backups are performed daily and restores are tested monthly. | Inspected backup logs and restore test records. | No exceptions noted. |
| C1.1 | Customer data is encrypted at rest with AES-256. | Inspected encryption settings for production data stores. | No exceptions noted. |

## Management's response to exceptions

For CC6.2, management introduced automated deprovisioning triggered directly by the HR system in May 2026, which removes access on the termination date.
