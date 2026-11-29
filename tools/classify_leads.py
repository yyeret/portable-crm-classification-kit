#!/usr/bin/env python3
"""Portable domain-first lead enrichment & classification runner.

Implements: Scripts (dedupe, domain cache, MQL touchpoint gate)
         -> Bounded Classifier (Jev)
         -> Stratified LLM/Human Review Packet.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
from jev_client import (  # noqa: E402
    AnthropicClient,
    ClaudeCliClient,
    CompanyPage,
    JevClient,
    accepted_choice,
    domain_url_candidates,
    email_domain,
    is_work_email,
    normalize_domain,
)


def load_json(path: Path, default):
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return default


def save_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


CONTEXT_COLUMNS = ("industry", "employees", "company_description", "country", "company_type")


def company_context(row: dict) -> str:
    """Optional CRM columns that give the classifier facts the homepage may not (empty if none supplied)."""
    parts = [f"{c}: {(row.get(c) or '').strip()}" for c in CONTEXT_COLUMNS if (row.get(c) or "").strip()]
    return "; ".join(parts)


def classify_funnel_bucket(icp_fit: str, person_role: str, engaged: bool) -> str:
    """Map company ICP fit, person role, and engagement into the final funnel bucket."""
    if icp_fit in {"fit", "adjacent"}:
        if person_role == "other":
            return "Skip (Non-Buyer Role)"
        if person_role == "unknown":
            return "Hold (Needs Role)"
        return "MQL" if engaged else "Pre-MQL"
    if icp_fit in {"peer_or_vendor", "wrong_icp"}:
        return "Skip (Non-Buyer)"
    return "Hold (Needs Evidence)"


def has_engagement(row: dict) -> bool:
    try:
        if int(float(row.get("touchpoints") or 0)) > 0:
            return True
    except ValueError:
        pass
    return bool((row.get("last_activity_date") or "").strip())


def resolve_company_domain(row: dict) -> str | None:
    site_domain = normalize_domain(row.get("website"))
    if site_domain:
        return site_domain
    email = (row.get("email") or "").strip()
    if is_work_email(email):
        return email_domain(email)
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description="Portable CRM lead classifier")
    parser.add_argument("--input", required=True, help="Input CSV file")
    parser.add_argument("--config", required=True, help="YAML questions config")
    parser.add_argument("--output-dir", required=True, help="Directory for outputs and caches")
    parser.add_argument("--max-records", type=int, default=100, help="Max contacts to process")
    parser.add_argument("--max-api-calls", type=int, default=25, help="Max external classifier/web calls")
    parser.add_argument(
        "--engine",
        choices=["claude-cli", "anthropic", "jev"],
        default="claude-cli",
        help="Classifier backend: claude-cli (Claude Team seat, no key), anthropic (API key), or jev",
    )
    parser.add_argument("--model", default=None, help="Optional model override for the selected engine")
    parser.add_argument("--offline", action="store_true", help="Skip network & classifier calls (deterministic dry run)")
    args = parser.parse_args()

    cfg = yaml.safe_load(Path(args.config).read_text(encoding="utf-8"))
    threshold = float(cfg.get("confidence_threshold", 0.75))
    questions = cfg["questions"]
    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    company_cache_path = out_dir / "company_cache.json"
    checkpoint_path = out_dir / "checkpoint.json"
    company_cache: dict[str, dict] = load_json(company_cache_path, {})
    checkpoint: dict[str, dict] = load_json(checkpoint_path, {})

    if args.offline:
        classifier = None
    elif args.engine == "claude-cli":
        classifier = ClaudeCliClient(model=args.model or "haiku")
    elif args.engine == "anthropic":
        classifier = AnthropicClient(model=args.model or "claude-haiku-4-5")
    else:
        classifier = JevClient(model=args.model or cfg.get("model", "jev-latest"))
    scraper = CompanyPage()
    api_calls = 0

    with open(args.input, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))

    results: list[dict] = []
    seen_emails: set[str] = set()
    stats = {"processed": 0, "deduped": 0, "cache_hits": 0, "mql": 0, "pre_mql": 0, "holds": 0}

    for row in rows[: args.max_records]:
        email = (row.get("email") or "").strip().casefold()
        if email and email in seen_emails:
            stats["deduped"] += 1
            continue
        if email:
            seen_emails.add(email)

        key = email or f"row:{len(results)}"
        if key in checkpoint:
            results.append(checkpoint[key])
            stats["cache_hits"] += 1
            continue

        domain = resolve_company_domain(row)
        engaged = has_engagement(row)
        company_info = company_cache.get(domain) if domain else None

        crm_ctx = company_context(row)
        if domain and not company_info:
            desc, source, diag = (None, None, [{"outcome": "offline_skip"}])
            if not args.offline and api_calls < args.max_api_calls:
                api_calls += 1
                desc, source, diag = scraper.description_with_fallback(domain_url_candidates(domain))
            if crm_ctx:  # CRM-held facts (industry, size, description) supplement or replace the homepage snippet
                desc = f"{desc}\nCRM record: {crm_ctx}" if desc else f"CRM record: {crm_ctx}"
                source = f"{source}+crm" if source else "crm"
            company_info = {
                "domain": domain,
                "name": (row.get("company") or "").strip() or None,
                "description": desc,
                "source": source,
                "company_model": "unknown",
                "icp_fit": "unknown",
                "confidence": 0.0,
            }
            if classifier and desc and api_calls < args.max_api_calls:
                api_calls += 1
                comp_q = {k: questions[k] for k in ("company_model", "icp_fit") if k in questions}
                ans = classifier.classify(
                    {"company_name": company_info["name"], "domain": domain, "description": desc},
                    comp_q,
                )["answers"]
                company_info["company_model"] = (
                    accepted_choice(ans.get("company_model"), questions["company_model"]["criteria"], threshold)
                    or "unknown"
                )
                company_info["icp_fit"] = (
                    accepted_choice(ans.get("icp_fit"), questions["icp_fit"]["criteria"], threshold)
                    or "unknown"
                )
                company_info["confidence"] = ans.get("icp_fit", {}).get("confidence", 0.0)
            company_cache[domain] = company_info

        person_role = "unknown"
        person_conf = 0.0
        title = (row.get("title") or "").strip() or None
        if classifier and title and api_calls < args.max_api_calls and "person_role" in questions:
            api_calls += 1
            p_ans = classifier.classify(
                {
                    "title": title,
                    "company_name": (company_info or {}).get("name") or row.get("company"),
                    "company_model": (company_info or {}).get("company_model", "unknown"),
                },
                {"person_role": questions["person_role"]},
            )["answers"].get("person_role", {})
            person_role = accepted_choice(p_ans, questions["person_role"]["criteria"], threshold) or "unknown"
            person_conf = p_ans.get("confidence", 0.0)

        icp_fit = (company_info or {}).get("icp_fit", "unknown")
        funnel_bucket = classify_funnel_bucket(icp_fit, person_role, engaged)

        if funnel_bucket == "MQL":
            stats["mql"] += 1
        elif funnel_bucket == "Pre-MQL":
            stats["pre_mql"] += 1
        elif funnel_bucket.startswith("Hold"):
            stats["holds"] += 1

        record = {
            **row,
            "resolved_domain": domain or "",
            "company_model": (company_info or {}).get("company_model", "unknown"),
            "icp_fit": icp_fit,
            "person_role": person_role,
            "person_confidence": person_conf,
            "has_engagement": engaged,
            "recommended_bucket": funnel_bucket,
        }
        checkpoint[key] = record
        results.append(record)
        stats["processed"] += 1

    save_json(company_cache_path, company_cache)
    save_json(checkpoint_path, checkpoint)

    out_csv = out_dir / "classified_leads.csv"
    if results:
        with open(out_csv, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=list(results[0].keys()))
            writer.writeheader()
            writer.writerows(results)

    review_packet = {
        "priority_proposals": [r for r in results if r["icp_fit"] in {"fit", "adjacent"}][:25],
        "stratified_sample_holds": [r for r in results if r["recommended_bucket"].startswith("Hold")][:5],
        "stratified_sample_skips": [r for r in results if r["recommended_bucket"].startswith("Skip")][:5],
    }
    save_json(out_dir / "llm_review_packet.json", review_packet)

    summary = (
        f"# Classification Run Summary\n\n"
        f"- Mode: `{'offline' if args.offline else args.engine}`\n"
        f"- Processed: {stats['processed']} (Deduped: {stats['deduped']}, Cache hits: {stats['cache_hits']})\n"
        f"- API/Web calls: {api_calls}/{args.max_api_calls}\n"
        f"- MQL (Fit + Engagement): {stats['mql']}\n"
        f"- Pre-MQL (Fit, No Touchpoint): {stats['pre_mql']}\n"
        f"- Hold (Missing/Low-Confidence Evidence): {stats['holds']}\n"
    )
    (out_dir / "run_summary.md").write_text(summary, encoding="utf-8")
    print(summary)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
