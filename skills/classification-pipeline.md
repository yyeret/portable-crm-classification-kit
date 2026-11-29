# Classification Pipeline Skill (Portable)

Use **Scripts → Bounded Classifier (Jev) → LLM Review** for every CRM enrichment and classification task.

## Core Rules

1. **Gate spend before enriching:** Deduplicate by email/LinkedIn URL, filter personal email domains (`gmail.com`, etc.), and screen at the **company/domain level** first (`company_cache.json`).
2. **Pass only clean, verified facts:** Never pass raw HTML blobs or stale CRM fields as current facts. Use `null` / `unknown` when unresolved.
3. **Require an explicit `unknown` exit and confidence gate (`0.75`):** Missing evidence or blocked scrapes are **holds**, never `wrong_icp` disqualifications.
4. **Decouple Fit from MQL:** ICP fit alone makes a contact `Pre-MQL`. Only promote to `MQL` when verified fit is paired with a real engagement touchpoint (`touchpoints > 0` or `last_activity_date`).
5. **Audit via stratified review:** Review all priority proposals plus a small stratified sample of holds/skips in `llm_review_packet.json` before importing changes back into your CRM.
