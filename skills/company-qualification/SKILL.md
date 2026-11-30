---
name: company-qualification
description: >
  Screen and qualify company domains against ICP criteria before spending on
  person-level enrichment. Use when evaluating company fit buckets (fit,
  adjacent, peer_or_vendor, wrong_icp, unknown) or reviewing domain-level
  classification results from the CRM classification pipeline.
---

# Company Qualification Skill (Portable)

Screen and qualify company domains against ICP criteria before spending on person-level enrichment.

## Buckets

| Bucket | Meaning | Next Action |
|---|---|---|
| `fit` | Plausible buyer in target market | Proceed to person classification / MQL check |
| `adjacent` | Right scale/org; relevance unconfirmed | Hold or light person check |
| `peer_or_vendor` | Consulting, agency, or competing vendor | Skip buyer spend (optionally route to partner track) |
| `wrong_icp` | Clearly outside target market | Skip buyer outreach |
| `unknown` | Missing description, HTTP 403, or DNS error | Route to research/cleanup queue (never `wrong_icp`) |
