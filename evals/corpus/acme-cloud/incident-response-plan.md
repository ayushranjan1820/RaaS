# Incident Response Plan

## Roles

The security on-call engineer is the first responder for all security alerts. For incidents rated Severity 1 or 2, an incident commander from the security team leads the response and a communications lead handles customer and regulator communications.

## Severity levels

Severity 1 means confirmed unauthorized access to customer data or a full platform outage. Severity 2 means a contained compromise or a major degradation. Severity 3 and 4 cover suspicious activity and minor issues. Severity 1 incidents must be acknowledged within 15 minutes, 24 hours a day.

## Detection and triage

Security alerts are triaged within 30 minutes. The on-call engineer classifies the event, opens an incident ticket and decides whether to escalate.

## Containment, eradication and recovery

Responders isolate affected hosts, revoke exposed credentials and preserve forensic evidence before remediation. Evidence is kept in a write-once storage bucket for at least one year.

## Customer notification

Affected customers are notified of a confirmed security incident involving their personal data without undue delay and in any case within 72 hours of confirmation. Notifications are sent by email to the customer's designated security contact and summarized on the status page.

## Post-incident review

A blameless post-incident review is completed within 10 business days of every Severity 1 or 2 incident. Action items are tracked to closure in the engineering backlog.

## Testing the plan

The incident response plan is tested at least twice a year with tabletop exercises, one of which simulates a ransomware scenario. The plan itself is reviewed annually.
