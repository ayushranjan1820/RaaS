---
name: caiq
description: "Answer Cloud Security Alliance CAIQ v4 questions with the expected Yes/No/NA conventions, shared-responsibility ownership and implementation descriptions."
metadata:
  topic: Cloud security
  keywords: [caiq, consensus assessments, cloud controls matrix, ccm, csa star, shared responsibility, ssrm, csp, cloud service provider, cloud service customer]
  templates: [caiq_v4]
---
# CAIQ v4 answering guide

The Consensus Assessments Initiative Questionnaire (CAIQ) v4 is the Cloud Security Alliance's
question set for the Cloud Controls Matrix (CCM) v4. It has 17 domains, such as A&A (audit and
assurance), CEK (cryptography, encryption and key management), IAM, and TVM (threat and
vulnerability management).

## Answer column conventions
- **"Yes"**: the control is implemented, as described in a cited passage.
- **"No"**: it is not implemented. Answer No only when a passage says so; otherwise abstain.
- **"NA"**: the control does not apply to the service (for example, physical security for a
  provider without its own data centres that relies on a cloud host). Explain why in the
  narrative.

## Shared responsibility (SSRM)
- Questions ask about the cloud service provider (CSP), meaning us. When a control is
  partly the customer's responsibility (CSC), say which part is ours and which is theirs.
- When a control is inherited from a cloud host, say it is inherited and cite the passage that
  names the host and its attestation. Do not claim the host's controls as our own.

## Implementation description
- Keep it to two to four sentences: what is done, how often, and the evidence (policy or
  report) it comes from.
- Use the customer-facing name of the service, not internal codenames.
- Never paste secrets, hostnames, IP ranges or internal ticket links, even if a passage contains
  them.

## Consistency
- Questions in one domain build on each other (for example CEK-01 policy, then CEK-03
  encryption at rest). Make sure the short values do not contradict each other.
