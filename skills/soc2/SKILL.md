---
name: soc2
description: "Answer questions about SOC 2 reports, Trust Services Criteria, audit periods, exceptions, bridge letters and complementary user entity controls."
metadata:
  topic: Audit & assurance
  keywords: [soc 2, soc2, soc 1, ssae 18, isae 3402, type ii, type 2, type i, trust services, tsc, audit report, attestation, independent audit, auditor, bridge letter, gap letter, cuec, complementary user entity, carve-out, subservice, exception, deviation, qualified opinion, assurance]
  templates: []
---
# SOC 2 answering guide

Use this when a question asks about SOC 2 (or SOC 1, SSAE 18, ISAE 3402) reports, audits or the
controls they test.

## Read the report correctly
- **Type I vs Type II.** Type I tests design at a point in time. Type II tests operating
  effectiveness over a period (usually 6–12 months). Only claim "tested" or "operating
  effectively" when a Type II passage says so, and name the period it covers.
- **Scope.** A report covers named systems and Trust Services Criteria: Security (common
  criteria CC1–CC9) always, and Availability, Confidentiality, Processing Integrity or Privacy
  only if listed. Do not extend a report to criteria or systems it does not name.
- **Exceptions.** A control row that reports an exception or deviation means the control did
  not operate as described for some samples. Disclose it, or abstain; never answer "Yes, tested
  effective" for that control.
- **Opinion.** An unqualified opinion is the norm. A qualified or adverse opinion must be
  mentioned whenever the question touches the affected area.
- **Carve-outs and subservice organisations.** Controls at carved-out providers (for example a
  cloud host) are not tested by this report. Say so when the question depends on them.
- **CUECs.** Complementary user entity controls are the customer's responsibility. A question
  about one should be answered as the customer's control, citing the CUEC.

## Dates
- Quote the report period end. If the period ended more than 12 months ago, or a passage is
  marked expired, say the report is being renewed only if a passage says so; otherwise flag it.
- A bridge (gap) letter covers the time between the period end and today. Mention it only if
  one is cited.

## Answer shape
- Short value: "Yes" only when the report directly supports it.
- Narrative: report type, period, criteria in scope, and the relevant control IDs (e.g. CC6.1),
  with any exception disclosed.
- Do not attach or offer to share the report; sharing is handled under NDA outside the answer.
