# Secure Development Lifecycle Standard

## Code review

Every change to production code requires a pull request approved by at least one engineer other than the author. Branch protection on the main branch prevents direct pushes and force pushes, and requires passing status checks before merge.

## Security testing in CI

Each pull request runs static application security testing (SAST), software composition analysis for vulnerable dependencies and secret scanning. A detected secret blocks the merge until it is removed and rotated.

## Vulnerability remediation

Vulnerabilities are remediated according to severity: critical within 7 days, high within 30 days, medium within 90 days and low on a best-effort basis. Exceptions require approval from the CISO.

## Penetration testing

An independent third party performs a penetration test of the platform at least once a year and after major architectural changes. Findings are tracked like any other vulnerability.

## Change management

Production deployments run only through the CI/CD pipeline from the main branch, and each deployment is traceable to an approved pull request. Emergency changes are reviewed retrospectively within two business days.

## Environments

Development, staging and production are separate environments in separate cloud subscriptions. Production customer data is never copied into development or staging; test environments use synthetic data.

## Open source

Open-source components must use a license from the approved list. An inventory of dependencies is generated as a software bill of materials (SBOM) for every release.

## Bug bounty

Acme Cloud runs a private bug bounty program and publishes a responsible disclosure policy with a security.txt file on its website.
