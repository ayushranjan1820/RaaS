# Business Continuity and Disaster Recovery Plan

## Recovery objectives

| Tier | Systems | RPO | RTO |
| --- | --- | --- | --- |
| Tier 1 | Customer-facing platform and API | 15 minutes | 4 hours |
| Tier 2 | Internal tooling and analytics | 24 hours | 48 hours |

## Architecture for resilience

The platform runs in two Azure regions, West Europe as the primary and North Europe as the secondary. Within the primary region, workloads are spread across three availability zones.

## Backups

Production databases use point-in-time restore with a 35-day window, and full backups are copied daily to the secondary region. Backups are encrypted and stored in immutable storage. A sample of backups is restored every month to verify they are usable.

## Disaster recovery testing

A full regional failover test is performed at least once a year. The most recent test, in September 2026, met the Tier 1 recovery objectives with a measured recovery time of 2 hours 40 minutes.

## Business continuity

Critical business functions, including support and incident response, can be run entirely remotely. Key roles have named deputies, and the plan is reviewed every year by the Head of Platform.

## Service availability

Acme Cloud commits to 99.9% monthly uptime for the platform in its service level agreement, with service credits if the commitment is missed. Current status and incident history are published on the public status page.
