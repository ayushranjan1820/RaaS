# RaaS — Problem, Value & User Journeys

## 1. The problem

B2B vendors must answer **security questionnaires** to close deals. This applies to SaaS, fintech, healthtech, IT services and enterprise software. The forms include:

- SIG Lite/Core, CAIQ v4, HECVAT and VSA questionnaires.
- Custom due-diligence questionnaires (DDQs) and RFP security sections.
- Vendor-risk portals such as OneTrust, Whistic and ServiceNow VRM.

| Pain | Impact |
|---|---|
| 150–1,000 questions per questionnaire | 10–40 hours of security, engineering and sales time each |
| 70–80 % of questions repeat across customers | People keep re-answering the same questions by hand |
| Answers come from stale docs and old spreadsheets | Misrepresentation risk; contractual and audit exposure |
| SMEs are a bottleneck | Deals stall for weeks; security teams burn out |
| No provenance | Auditors and legal can't trace why an answer was given |

## 2. What RaaS does

RaaS is a multi-tenant SaaS that answers questionnaires autonomously, end to end:

1. **Ingests** the company's security knowledge: SOC 2 reports, ISO certificates, policies, architecture docs and past questionnaires. Classification and ACLs are enforced throughout.
2. **Parses** a new questionnaire file, keeping its layout, dropdowns and formatting.
3. **Drafts** every answer with **citations to the exact paragraph**, deterministically checked to exist in the source.
4. **Verifies** answers against **live systems** (GitHub, Entra ID, Azure) through a governed, read-only MCP gateway.
5. **Scores confidence** and **routes** uncertain answers to the right SME in Slack or in the app. Everything else proceeds.
6. **Exports** the original file byte-for-byte, changing only the answer cells. Every step is audited.

## 3. Why companies buy it

- **Time.** Turnaround drops from weeks to hours. SMEs review only the uncertain 10–20 % of questions.
- **Accuracy and trust.**
  - Every answer has a verifiable citation and, where possible, live evidence.
  - The system abstains when evidence is insufficient, instead of guessing.
- **Consistency.** One approved answer library, with version history and stale-answer detection.
- **Governance.**
  - Strict tenant isolation and document ACLs.
  - Disclosure levels: public vs under NDA.
  - Read-only connectors and a full audit trail.
- **Data residency.** An "Azure-only" model policy and a future deploy-in-your-own-Azure option.

**Competitive landscape:** Loopio, Responsive, Conveyor, Vanta Questionnaires, SafeBase, AutoRFP.ai.

**Our differentiators:**
- Live MCP verification of answers.
- Deterministic citation verification, with abstain-by-default.
- Enterprise-grade isolation that can be self-hosted.

## 4. Personas

| Persona | Role | Key jobs |
|---|---|---|
| Workspace Admin | `admin` | SSO, members, groups, connectors, thresholds, model policy, billing |
| Knowledge Manager / GRC lead | `knowledge_manager` | Curate documents and the answer library, set ACLs and classification, own topics, approve answers |
| Deal owner / Sales Engineer | `editor` | Upload questionnaires, confirm mapping, track progress, export |
| SME reviewer (Eng / Legal / HR) | `reviewer` | Review routed answers in Slack or in the app |
| Auditor / Viewer | `viewer` | Read answers, citations and the audit trail |

## 5. User journey

1. **Onboard.**
   - Sign up; a workspace (tenant) is created.
   - Set up SSO through Keycloak (brokering Entra, Google or Okta).
   - Invite members and create groups.
   - Map **topic owners**, for example "Encryption" → Security-Eng.
   - Define the **externally-disclosable group set**: which documents a questionnaire run may draw on.
2. **Build knowledge.**
   - Upload the SOC 2 report, ISO certificate, policies, architecture PDFs and past XLSX questionnaires.
   - Each upload gets a **classification** (public / NDA / internal / restricted) and **group ACLs**.
   - An ingestion board shows progress.
   - Past question/answer rows become the **Answer Library**. Each library answer inherits the classification and ACLs of its sources.
3. **Connect live systems (read-only).** GitHub App, Entra ID (Graph admin consent), Azure subscription (Reader role).
4. **New questionnaire.**
   - Upload the file and set the customer, due date and **disclosure level**.
   - Structure detection runs. Known templates are parsed deterministically. Otherwise the Flue workbook agent proposes a structure, with manual column mapping as the fallback.
   - Confirm the mapping preview.
   - Review the cost and time estimate, then **Run**.
5. **Autonomous run.** A live grid shows each question moving through drafting → verifying → ready / needs review. Each answer has:
   - a short value (Yes / No / N/A or a dropdown value),
   - a narrative,
   - citations with highlighted source passages,
   - live evidence,
   - a confidence score.
6. **Human in the loop.**
   - Answers below the tenant threshold (default 0.90) go to the topic owner, through the in-app queue or a Slack card.
   - Only those questions pause; the rest of the run continues.
7. **Review and approve.**
   - Side-by-side source viewer with edit, approve and bulk-approve.
   - A consistency check flags contradictions between answers.
   - Approved answers flow back into the library, versioned.
   - By default, human sign-off is required before export.
8. **Export.**
   - The original file comes back with only the answer cells changed.
   - DOCX and CSV exports and an evidence pack are also available.
   - The export is audited.
9. **Ongoing.**
   - Stale-answer detection: a source was superseded, a certificate expired, or live posture changed.
   - Analytics: hours saved, auto-fill rate, cost per questionnaire, SME bottlenecks.

## 6. Success metrics

| Metric | Target |
|---|---|
| Auto-drafted answers accepted unchanged | ≥ 70 % after library warm-up |
| Time to first complete draft (300 questions) | ≤ 30 min p95 |
| Supported-citation precision | ≥ 0.90 (quote-exists rate 100 %) |
| Cross-tenant or ACL leaks | 0 (CI-gated) |
| LLM cost per 300-question run | ≤ $35 on the first run; ≤ $10 with ≥ 50 % library reuse |
