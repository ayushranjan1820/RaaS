/**
 * Indexed passages of the fictional "Acme Cloud" documents, used by the mock search backend.
 * Every control, figure and finding here is invented.
 */
import type { ChunkKind } from "./types";

export interface FixturePassage {
  chunkId: string;
  documentId: string;
  ordinal: number;
  kind: ChunkKind;
  headingPath: string[];
  pageStart: number | null;
  pageEnd: number | null;
  controlId?: string;
  tscRefs?: string[];
  exceptionNoted?: boolean;
  text: string;
}

export const FIXTURE_PASSAGES: FixturePassage[] = [
  {
    chunkId: "chk-soc2-cc61",
    documentId: "doc-soc2",
    ordinal: 41,
    kind: "control_row",
    headingPath: ["Section 4", "Logical and Physical Access Controls"],
    pageStart: 42,
    pageEnd: 42,
    controlId: "CC6.1",
    tscRefs: ["CC6.1"],
    text: "CC6.1 Production access requires SSO with phishing-resistant MFA through the corporate identity provider. Tested: inspected the identity provider configuration and a sample of 25 production logins. Result: no exceptions noted.",
  },
  {
    chunkId: "chk-soc2-cc62",
    documentId: "doc-soc2",
    ordinal: 42,
    kind: "control_row",
    headingPath: ["Section 4", "Logical and Physical Access Controls"],
    pageStart: 43,
    pageEnd: 43,
    controlId: "CC6.2",
    tscRefs: ["CC6.2"],
    exceptionNoted: true,
    text: "CC6.2 Access for leavers is revoked within one business day of termination. Tested: compared HR termination records with deprovisioning tickets for 40 leavers. Result: exception noted — 2 of 40 accounts were revoked after 3 business days.",
  },
  {
    chunkId: "chk-soc2-cc72",
    documentId: "doc-soc2",
    ordinal: 57,
    kind: "control_row",
    headingPath: ["Section 4", "System Operations"],
    pageStart: 51,
    pageEnd: 51,
    controlId: "CC7.2",
    tscRefs: ["CC7.2", "CC7.3"],
    text: "CC7.2 Security events from production workloads are forwarded to the SIEM and triaged by the on-call security engineer within 30 minutes. Tested: inspected alert routing rules and 25 triaged alerts. Result: no exceptions noted.",
  },
  {
    chunkId: "chk-iso-scope",
    documentId: "doc-iso",
    ordinal: 0,
    kind: "text",
    headingPath: ["Certificate of Registration"],
    pageStart: 1,
    pageEnd: 1,
    text: "Acme Cloud Ltd operates an information security management system that complies with ISO/IEC 27001:2022 for the development and operation of the Acme Cloud platform, in accordance with the Statement of Applicability version 4.",
  },
  {
    chunkId: "chk-isp-roles",
    documentId: "doc-isp",
    ordinal: 3,
    kind: "text",
    headingPath: ["Information Security Policy", "Roles and responsibilities"],
    pageStart: 4,
    pageEnd: 5,
    text: "The Chief Information Security Officer owns this policy and reviews it at least annually. Every employee and contractor completes security awareness training at onboarding and every twelve months thereafter.",
  },
  {
    chunkId: "chk-access-review",
    documentId: "doc-access",
    ordinal: 6,
    kind: "text",
    headingPath: ["Access Control Policy", "Access reviews"],
    pageStart: 7,
    pageEnd: 7,
    text: "System owners review privileged access to production quarterly and all other access semi-annually. Access that is no longer required is removed within five business days of the review.",
  },
  {
    chunkId: "chk-crypto-rest",
    documentId: "doc-crypto",
    ordinal: 2,
    kind: "text",
    headingPath: ["Cryptography & Key Management Standard", "Data at rest"],
    pageStart: 3,
    pageEnd: 3,
    text: "Customer data at rest is encrypted with AES-256 using keys held in a managed key vault. Keys are rotated every 12 months, and customers on the Enterprise plan may supply their own customer-managed keys.",
  },
  {
    chunkId: "chk-crypto-transit",
    documentId: "doc-crypto",
    ordinal: 3,
    kind: "text",
    headingPath: ["Cryptography & Key Management Standard", "Data in transit"],
    pageStart: 4,
    pageEnd: 4,
    text: "All data in transit over public networks is encrypted with TLS 1.2 or higher. TLS 1.0 and 1.1 are disabled on every public endpoint, and HSTS is enforced for web traffic.",
  },
  {
    chunkId: "chk-irp-notify",
    documentId: "doc-irp",
    ordinal: 9,
    kind: "text",
    headingPath: ["Incident Response Plan", "Customer notification"],
    pageStart: 12,
    pageEnd: 12,
    text: "Affected customers are notified of a confirmed security incident involving their data without undue delay and in any case within 72 hours of confirmation.",
  },
  {
    chunkId: "chk-bcp-targets",
    documentId: "doc-bcp",
    ordinal: 4,
    kind: "table",
    headingPath: ["Business Continuity & Disaster Recovery Plan", "Recovery objectives"],
    pageStart: 6,
    pageEnd: 6,
    text: "Tier | RPO | RTO\nTier 1 (customer-facing platform) | 15 minutes | 4 hours\nTier 2 (internal tooling) | 24 hours | 48 hours\nDisaster recovery is tested at least annually with a full regional failover.",
  },
  {
    chunkId: "chk-hr-screening",
    documentId: "doc-hr",
    ordinal: 1,
    kind: "text",
    headingPath: ["People Security & Background Screening Standard", "Screening"],
    pageStart: 2,
    pageEnd: 2,
    text: "Background checks are completed for all employees before their start date, to the extent permitted by local law, and are repeated for staff moving into privileged engineering roles.",
  },
  {
    chunkId: "chk-caiq-mfa",
    documentId: "doc-caiq-2026",
    ordinal: 88,
    kind: "text",
    headingPath: ["IAM-14", "Strong authentication"],
    pageStart: null,
    pageEnd: null,
    text: "Q: Are strong authentication capabilities (e.g. MFA) required for all access to the production environment? A: Yes. All production access requires SSO with phishing-resistant MFA.",
  },
  {
    chunkId: "chk-dpa-old-subprocessors",
    documentId: "doc-dpa-old",
    ordinal: 5,
    kind: "text",
    headingPath: ["Data Processing Addendum", "Sub-processors"],
    pageStart: 6,
    pageEnd: 6,
    text: "Acme Cloud gives customers 14 days' notice before engaging a new sub-processor.",
  },
];
