---
name: classification-pipeline
description: >
  Run the CRM-agnostic 3-tier lead enrichment and classification funnel
  (Scripts -> Bounded Classifier -> LLM Review) on CSV exports to separate ICP
  fit, engagement (MQL vs Pre-MQL), and buyer/influencer roles. Use when
  triaging, qualifying, or classifying lead/contact CSVs from HubSpot,
  Salesforce, or spreadsheets.
---

# Classification Pipeline Skill (Portable)

Use **Scripts -> Bounded Classifier (Claude Haiku / Jev) -> LLM Review** for every CRM enrichment and classification task.

## Core Rules

1. **Gate spend before enriching:** Deduplicate by email/LinkedIn URL, filter personal email domains (`gmail.com`, etc.), and screen at the **company/domain level** first (`company_cache.json`).
2. **Pass only clean, verified facts:** Never pass raw HTML blobs or stale CRM fields as current facts. Use `null` / `unknown` when unresolved.
3. **Require an explicit `unknown` exit and confidence gate (`0.75`):** Missing evidence or blocked scrapes are **holds**, never `wrong_icp` disqualifications.
4. **Decouple Fit from MQL:** ICP fit alone makes a contact `Pre-MQL`. Only promote to `MQL` when verified fit is paired with a real engagement touchpoint (`touchpoints > 0` or `last_activity_date`).
5. **Gate buckets on person role:** A fit or adjacent company becomes `MQL` / `Pre-MQL` only when the contact's role is `buyer` or `influencer` (`other` -> `Skip (Non-Buyer Role)`, `unknown` -> `Hold (Needs Role)`).
6. **Audit via stratified review:** Review all priority proposals plus a small stratified sample of holds/skips in `llm_review_packet.json` before importing changes back into your CRM.

## Running the Bundled Pipeline

The plugin bundles `tools/classify_leads.py` and default questions in `config/icp_questions.yaml` relative to the plugin root (`../../` from this skill directory, or `${CLAUDE_PLUGIN_ROOT}` when available).

1. Ensure `pyyaml` is installed (`pip install -r <plugin-root>/requirements.txt`).
2. Customize or copy `<plugin-root>/config/icp_questions.yaml` for the user's ICP criteria.
3. Run offline triage first to verify deduplication and domain grouping:

```bash
python3 <plugin-root>/tools/classify_leads.py \
  --input leads.csv \
  --config <plugin-root>/config/icp_questions.yaml \
  --output-dir out_triage \
  --offline
```

4. Run bounded classification with `--engine claude-cli` (uses Claude Team seat), `--engine anthropic` (`ANTHROPIC_API_KEY`), or `--engine jev` (`JEV_API_TOKEN`):

```bash
python3 <plugin-root>/tools/classify_leads.py \
  --input leads.csv \
  --config <plugin-root>/config/icp_questions.yaml \
  --output-dir out_run \
  --engine claude-cli \
  --max-records 50 \
  --max-api-calls 25
```

5. Inspect `out_run/run_summary.md` and `out_run/llm_review_packet.json` before importing `out_run/classified_leads.csv` back into the CRM.
