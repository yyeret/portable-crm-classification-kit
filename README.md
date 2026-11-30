# Portable CRM Enrichment & Classification Kit

A self-contained, CRM-agnostic toolkit implementing the **Scripts → Bounded Classifier (Claude Haiku / Jev) → LLM Review** funnel for lead enrichment, ICP screening, and MQL/SQL separation.

It has **no dependency on any specific CRM** (works with CSV exports from HubSpot, Salesforce, or spreadsheets) and **contains no API keys or internal credentials**.

---

## Install as a Claude Code Plugin

Add this repository as a Claude Code plugin marketplace and install the `portable-crm-classification` plugin (which includes the `classification-pipeline` and `company-qualification` skills plus the bundled `tools/` and `config/`):

In Claude Code:
```text
/plugin marketplace add yyeret/portable-crm-classification-kit
/plugin install portable-crm-classification@portable-crm-classification-kit
```

Or from your terminal:
```bash
claude plugin marketplace add yyeret/portable-crm-classification-kit
claude plugin install portable-crm-classification@portable-crm-classification-kit
```

---

## Prerequisites

1. **Python 3.10+**
2. **PyYAML** (`pip install -r requirements.txt`)
3. **Choose one classifier backend:**
   - **Claude Team subscription (`--engine claude-cli`, default — no API key needed):** Requires [Claude Code CLI](https://docs.anthropic.com/en/docs/claude-code) logged into your Claude Team seat (`claude login`). Uses `claude -p --model haiku --json-schema` with your seat quota. Best for bounded batches (e.g. 50–100 records per run).
   - **Anthropic API (`--engine anthropic`):** Uses `ANTHROPIC_API_KEY` (`console.anthropic.com`, billed separately from a Team seat) with `claude-haiku-4-5` + Native Structured Outputs (`output_config.format`). Best for high-volume unattended runs (thousands of rows).
   - **Jev (`--engine jev`):** Uses `JEV_API_TOKEN` (`api.typesafe.ai/v1/systemone`).
   - **Offline (`--offline`):** Runs deterministic deduplication, domain grouping, and MQL touchpoint gating with zero network or model calls.

---

## Quickstart

```bash
# 1. Install the single dependency
pip install -r requirements.txt

# 2. Test deterministic triage + caching without any network/model calls
python3 tools/classify_leads.py \
  --input sample_leads.csv \
  --config config/icp_questions.yaml \
  --output-dir out_test \
  --offline

# 3. Run with your Claude Team subscription (no API key needed)
python3 tools/classify_leads.py \
  --input your_hubspot_export.csv \
  --config config/icp_questions.yaml \
  --output-dir out_run1 \
  --engine claude-cli \
  --max-records 50 \
  --max-api-calls 25

# 4. Or run high-volume batches with an Anthropic API key
export ANTHROPIC_API_KEY="sk-ant-..."
python3 tools/classify_leads.py \
  --input your_hubspot_export.csv \
  --config config/icp_questions.yaml \
  --output-dir out_run1 \
  --engine anthropic \
  --max-records 500 \
  --max-api-calls 250
```

---

## Input columns

Required: `email`. Used when present: `first_name`, `last_name`, `title`, `company`, `website`, `touchpoints`, `last_activity_date`.

Optional CRM context columns, passed to the company classifier next to the homepage snippet (they fill the gap when a homepage is thin or missing): `industry`, `employees`, `company_description`, `country`, `company_type`.

Buckets: a fit or adjacent company becomes `MQL` / `Pre-MQL` only when the contact's role is `buyer` or `influencer`. Role `other` gives `Skip (Non-Buyer Role)`; role `unknown` gives `Hold (Needs Role)`.

---

## How It Works (3-Tier Funnel)

1. **Tier 1 — Deterministic Scripts & Caching (Zero LLM Cost):**
   - Deduplicates contacts and filters personal/free-mail domains (`gmail.com`, etc.).
   - Groups contacts by **work-email domain** so 10 contacts at one company share 1 homepage fetch and 1 company classification (`company_cache.json`).
   - Fetches public homepage metadata/visible text via an SSRF-safe HTTP client (`CompanyPage` in `tools/jev_client.py`).
   - Separates **ICP Fit** from **Engagement** (`touchpoints` / `last_activity_date`): fit without a touchpoint is labeled `Pre-MQL`, never `MQL`.

2. **Tier 2 — Bounded Classifier (`Claude Haiku` / `Jev`):**
   - Receives a compact JSON `state` of resolved facts (never raw noisy HTML or unverified fields) and the multiple-choice questions in `config/icp_questions.yaml` enforced via strict JSON Schema.
   - Every question includes an `unknown` option; answers below `confidence_threshold` (`0.75`) are held for review rather than guessed.

3. **Tier 3 — Bounded LLM / Human Review (`llm_review_packet.json`):**
   - Outputs `classified_leads.csv`, `run_summary.md`, and a compact `llm_review_packet.json` containing all priority proposals plus a stratified sample of holds/skips for QA before you import back into your CRM.
