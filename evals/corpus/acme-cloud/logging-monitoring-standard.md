# Logging and Monitoring Standard

## What is logged

Authentication events, administrative actions, changes to access rights, and access to customer data by support staff are logged on every production system. Application logs never contain passwords, secrets or full payment card numbers.

## Centralization and retention

Logs are forwarded to the central security information and event management (SIEM) system. Security logs are retained for 13 months, with the most recent 90 days searchable online.

## Integrity

Log storage is append-only and access to logs is restricted to the security and platform teams. Clocks on all systems are synchronized with a trusted NTP source.

## Monitoring and alerting

Detection rules cover impossible travel, privilege escalation, mass downloads and disabled security tooling. The security operations function monitors alerts 24 hours a day, seven days a week, with an external managed detection and response partner covering nights and weekends.

## Customer audit logs

Customers can view an audit log of user activity in their workspace in the console and export it, or stream it to their own SIEM. Customer audit logs are kept for one year.
