# Access Control Policy

## Principles

Access is granted on the principle of least privilege and on a need-to-know basis. Shared accounts are prohibited, except for documented break-glass accounts whose credentials are held in the vault and whose use alerts the security team.

## Authentication

All workforce access to corporate applications goes through single sign-on (SSO) with the corporate identity provider. Phishing-resistant multi-factor authentication using FIDO2 security keys is mandatory for all employees. SMS one-time codes are not permitted as a second factor.

## Password requirements

Where passwords are still used, they must be at least 14 characters long and are checked against a list of breached passwords. Passwords are not rotated on a schedule but must be changed immediately if compromise is suspected.

## Privileged access

Administrative access to production infrastructure uses just-in-time elevation through the privileged access management (PAM) tool, limited to a maximum of four hours per session and approved by a second engineer. All privileged sessions are recorded.

## Provisioning and deprovisioning

Access is requested through the service desk and approved by the asset owner. When an employee leaves, HR triggers deprovisioning and all access is revoked within one business day of the termination date. Role changes trigger a review of existing entitlements within five business days.

## Access reviews

Owners review privileged access to production every quarter and all other access every six months. Access that is no longer needed is removed within five business days of the review, and review evidence is retained for audit.

## Customer access to the platform

Customers sign in to the Acme Cloud console with SAML 2.0 or OpenID Connect single sign-on from their own identity provider, or with email and password plus TOTP multi-factor authentication. Customer administrators can enforce MFA for every user in their organization and can provision users with SCIM.
