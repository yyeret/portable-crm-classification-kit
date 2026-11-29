"""Portable primitives for bounded CRM classification: Jev client, SSRF-safe
public homepage scraping, work-email filtering, and confidence gating.
"""

from __future__ import annotations

import html
import ipaddress
import json
import os
import socket
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser

PERSONAL_EMAIL_DOMAINS = {
    "gmail.com", "googlemail.com", "yahoo.com", "yahoo.co.uk", "hotmail.com",
    "outlook.com", "live.com", "msn.com", "icloud.com", "me.com", "mac.com",
    "aol.com", "proton.me", "protonmail.com", "gmx.com", "mail.com", "yandex.com",
}

ABOUT_PATH_CANDIDATES = [
    "/about", "/about-us", "/company", "/corporate", "/who-we-are",
]


def email_domain(email: str | None) -> str | None:
    if not email or "@" not in email:
        return None
    domain = email.rsplit("@", 1)[1].strip().casefold()
    return domain or None


def is_work_email(email: str | None) -> bool:
    domain = email_domain(email)
    return bool(domain) and domain not in PERSONAL_EMAIL_DOMAINS


def normalize_domain(website_or_domain: str | None) -> str | None:
    if not website_or_domain:
        return None
    raw = website_or_domain.strip()
    if not raw:
        return None
    if "://" not in raw:
        raw = "https://" + raw
    host = (urllib.parse.urlparse(raw).hostname or "").strip().casefold()
    if host.startswith("www."):
        host = host[4:]
    return host or None


def domain_url_candidates(domain: str) -> list[str]:
    bare = domain[4:] if domain.startswith("www.") else domain
    return [f"https://{bare}", f"https://www.{bare}"] + [
        f"https://{bare}{path}" for path in ABOUT_PATH_CANDIDATES
    ]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        return None


class _MetaDescription(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.description = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "meta":
            return
        values = {key.casefold(): value or "" for key, value in attrs}
        if (values.get("name") or values.get("property") or "").casefold() in {"description", "og:description"}:
            content = " ".join(html.unescape(values.get("content", "")).split())
            if len(content) > len(self.description):
                self.description = content[:500]


class _VisibleText(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._tag: str | None = None
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"h1", "h2", "p", "li"}:
            self._tag = tag

    def handle_endtag(self, tag: str) -> None:
        if tag == self._tag:
            self._tag = None

    def handle_data(self, data: str) -> None:
        if self._tag and len(" ".join(self.parts)) < 1_500:
            cleaned = " ".join(html.unescape(data).split())
            if cleaned:
                self.parts.append(cleaned)

    @property
    def text(self) -> str | None:
        value = " ".join(self.parts)
        return value[:1_500] if len(value) >= 80 else None


class CompanyPage:
    """SSRF-safe fetch of a public company homepage with bounded redirects."""

    MAX_REDIRECTS = 3

    @staticmethod
    def _validate_url(url: str) -> tuple[str | None, dict | None]:
        if "://" not in url:
            url = "https://" + url
        parsed = urllib.parse.urlparse(url)
        host = (parsed.hostname or "").casefold()
        if parsed.scheme != "https" or not host or parsed.port not in (None, 443):
            return None, {"outcome": "blocked_nonpublic_url"}
        if host == "localhost" or host.endswith((".local", ".internal")):
            return None, {"outcome": "blocked_nonpublic_url"}
        try:
            addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
            if not addresses or any(not ipaddress.ip_address(item[4][0]).is_global for item in addresses):
                return None, {"outcome": "blocked_nonpublic_address"}
        except (OSError, ValueError):
            return None, {"outcome": "dns_error"}
        return parsed.geturl(), None

    def _fetch(self, url: str) -> tuple[str | None, str | None, dict]:
        current, error = self._validate_url(url)
        if error:
            return None, None, error
        hops: list[dict] = []
        opener = urllib.request.build_opener(_NoRedirect())
        for _ in range(self.MAX_REDIRECTS + 1):
            assert current is not None
            try:
                req = urllib.request.Request(current, headers={"User-Agent": "portable-crm-classifier/1.0"})
                with opener.open(req, timeout=10) as resp:
                    ctype = resp.headers.get("Content-Type", "")
                    if "html" not in ctype.casefold():
                        return None, current, {"outcome": "non_html_response", "http_status": resp.status}
                    return resp.read(150_000).decode("utf-8", errors="replace"), current, {
                        "outcome": "fetched", "http_status": resp.status,
                    }
            except urllib.error.HTTPError as exc:
                if exc.code not in {301, 302, 303, 307, 308}:
                    return None, current, {"outcome": "http_error", "http_status": exc.code}
                loc = exc.headers.get("Location")
                if not loc or len(hops) >= self.MAX_REDIRECTS:
                    return None, current, {"outcome": "redirect_stopped", "http_status": exc.code}
                next_url, err = self._validate_url(urllib.parse.urljoin(current, loc))
                hops.append({"from": current, "to": next_url})
                if err:
                    return None, current, err
                current = next_url
            except (OSError, ValueError, urllib.error.URLError) as exc:
                return None, current, {"outcome": "network_error", "error_type": type(exc).__name__}
        return None, current, {"outcome": "redirect_stopped"}

    def description_with_fallback(self, urls: list[str]) -> tuple[str | None, str | None, list[dict]]:
        attempts: list[dict] = []
        for url in urls:
            body, final_url, diag = self._fetch(url)
            attempts.append({"url": url, **diag})
            if not body:
                continue
            meta = _MetaDescription()
            meta.feed(body)
            if meta.description:
                return meta.description, "public_website_meta", attempts
            vis = _VisibleText()
            vis.feed(body)
            if vis.text:
                return vis.text, "public_website_visible_text", attempts
        return None, None, attempts


class JevClient:
    """Thin client for the typesafe.ai systemone bounded classifier."""

    def __init__(self, token: str | None = None, model: str = "jev-latest"):
        self.token = (token or os.environ.get("JEV_API_TOKEN", "")).strip()
        self.model = model
        if not self.token:
            raise RuntimeError("JEV_API_TOKEN is not set in the environment.")

    def classify(self, state: dict, questions: dict) -> dict:
        body = json.dumps({
            "model": self.model,
            "state": json.dumps(state, ensure_ascii=False),
            "questions": questions,
        }).encode("utf-8")
        req = urllib.request.Request(
            "https://api.typesafe.ai/v1/systemone",
            data=body,
            method="POST",
            headers={
                "Authorization": f"Bearer {self.token}",
                "Content-Type": "application/json",
                "User-Agent": "portable-crm-classifier/1.0",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=45) as resp:
                result = json.load(resp)
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f"Jev HTTP {exc.code}") from exc
        if not isinstance(result, dict) or not isinstance(result.get("answers"), dict):
            raise RuntimeError("Unexpected Jev response shape")
        return result


def build_classification_schema(questions: dict) -> dict:
    """Build a strict JSON Schema for bounded multiple-choice + confidence output."""
    answer_props = {}
    required_q = []
    for q_name, q_cfg in questions.items():
        choices = list((q_cfg.get("criteria") or {}).keys())
        if "unknown" not in choices:
            choices.append("unknown")
        answer_props[q_name] = {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "choice": {"type": "string", "enum": choices},
                "confidence": {"type": "number", "minimum": 0.0, "maximum": 1.0},
            },
            "required": ["choice", "confidence"],
        }
        required_q.append(q_name)
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "answers": {
                "type": "object",
                "additionalProperties": False,
                "properties": answer_props,
                "required": required_q,
            }
        },
        "required": ["answers"],
    }


def _classification_prompt(state: dict, questions: dict) -> str:
    return (
        "Classify the following record strictly from the supplied state. "
        "Do not guess beyond the supplied facts; use 'unknown' when evidence is missing or ambiguous.\n\n"
        f"STATE:\n{json.dumps(state, ensure_ascii=False, indent=2)}\n\n"
        f"QUESTIONS:\n{json.dumps(questions, ensure_ascii=False, indent=2)}"
    )


class AnthropicClient:
    """Claude Haiku + Native Structured Outputs via ANTHROPIC_API_KEY (for high-volume runs)."""

    def __init__(self, token: str | None = None, model: str = "claude-haiku-4-5"):
        self.token = (token or os.environ.get("ANTHROPIC_API_KEY", "")).strip()
        self.model = model
        if not self.token:
            raise RuntimeError("ANTHROPIC_API_KEY is not set in the environment.")

    def classify(self, state: dict, questions: dict) -> dict:
        schema = build_classification_schema(questions)
        body = json.dumps({
            "model": self.model,
            "max_tokens": 400,
            "temperature": 0.0,
            "messages": [{"role": "user", "content": _classification_prompt(state, questions)}],
            "output_config": {"format": {"type": "json_schema", "schema": schema}},
        }).encode("utf-8")
        req = urllib.request.Request(
            "https://api.anthropic.com/v1/messages",
            data=body,
            method="POST",
            headers={
                "x-api-key": self.token,
                "anthropic-version": "2023-06-01",
                "Content-Type": "application/json",
                "User-Agent": "portable-crm-classifier/1.0",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=45) as resp:
                result = json.load(resp)
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f"Anthropic HTTP {exc.code}") from exc
        text = "".join(
            block.get("text", "") for block in result.get("content", []) if block.get("type") == "text"
        )
        parsed = json.loads(text)
        if not isinstance(parsed, dict) or not isinstance(parsed.get("answers"), dict):
            raise RuntimeError("Unexpected Anthropic structured output shape")
        return parsed


class ClaudeCliClient:
    """Claude Code CLI (`claude -p`) using your Claude Team subscription — no API key needed."""

    def __init__(self, model: str = "haiku"):
        self.model = model

    def classify(self, state: dict, questions: dict) -> dict:
        schema = json.dumps(build_classification_schema(questions))
        cmd = [
            "claude",
            "-p",
            "--model",
            self.model,
            "--output-format",
            "json",
            "--json-schema",
            schema,
            "--no-session-persistence",
            "--tools",
            "",
        ]
        proc = subprocess.run(
            cmd,
            input=_classification_prompt(state, questions),
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"claude CLI failed (exit {proc.returncode}): {proc.stderr.strip()}")
        payload = json.loads(proc.stdout)
        if isinstance(payload, list):  # newer CLI emits the full event stream; the verdict is the last "result" event
            payload = next((e for e in reversed(payload) if isinstance(e, dict) and e.get("type") == "result"), {})
        structured = payload.get("structured_output")
        if isinstance(structured, dict) and isinstance(structured.get("answers"), dict):
            return structured
        result_text = payload.get("result", "")
        parsed = json.loads(result_text) if isinstance(result_text, str) else result_text
        if not isinstance(parsed, dict) or not isinstance(parsed.get("answers"), dict):
            raise RuntimeError("Unexpected claude CLI structured output shape")
        return parsed


def accepted_choice(answer: dict | None, criteria: dict, threshold: float) -> str | None:
    if not isinstance(answer, dict):
        return None
    choice = answer.get("choice")
    conf = answer.get("confidence")
    if choice not in criteria or choice == "unknown" or not isinstance(conf, (int, float)):
        return None
    return choice if conf >= threshold else None
