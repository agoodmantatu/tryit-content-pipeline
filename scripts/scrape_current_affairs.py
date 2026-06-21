#!/usr/bin/env python3
"""
TryIT — Current Affairs Scraper (ZERO COST)
=============================================
Pulls from FREE public RSS feeds only (PIB, major news outlets' public
RSS — no paid news API, no Feedly Enterprise subscription).

Summarization uses the SAME free-tier providers already wired into the
question generation pipeline (Cerebras/Groq free tiers) — no new cost
surface introduced. If those keys aren't set, falls back to a simple
extractive summary (first 2-3 sentences) so the pipeline NEVER blocks
on AI availability.

Runs via GitHub Actions cron — completely free on a public repo.
Writes to Supabase via service_role key (also free tier).

Usage:
  python scrape_current_affairs.py --max-items 15
"""

import os
import sys
import re
import json
import hashlib
import argparse
import time
from datetime import date, datetime

try:
    import feedparser
except ImportError:
    print("Missing dependency. Run: pip install feedparser --break-system-packages")
    sys.exit(1)

try:
    import requests
except ImportError:
    print("Missing dependency. Run: pip install requests --break-system-packages")
    sys.exit(1)

try:
    from bs4 import BeautifulSoup
    HAS_BS4 = True
except ImportError:
    HAS_BS4 = False


# Browser-like headers — many Indian govt sites (PIB included) silently
# reject requests with no/default User-Agent, treating them as bots.
FEED_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                  "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36",
    "Accept": "application/rss+xml, application/xml, text/xml, */*",
}


def strip_html(raw: str) -> str:
    """Removes HTML tags/attributes before any keyword matching or
    summarization. Critical fix: RSS summary fields often contain full
    HTML (e.g. <table border="0">...), and raw keyword matching against
    unstripped HTML can false-positive on attribute values like
    border="0" matching a real content keyword like 'border'."""
    if not raw:
        return ""
    if HAS_BS4:
        text = BeautifulSoup(raw, "html.parser").get_text(separator=" ")
    else:
        text = re.sub(r'<[^>]+>', ' ', raw)
    return re.sub(r'\s+', ' ', text).strip()


# ── FREE, PUBLIC RSS FEEDS ONLY — no paid news aggregator subscription ────
RSS_SOURCES = [
    {"name": "PIB India",        "url": "https://pib.gov.in/RssMain.aspx?ModId=6&Lang=1&Regid=3", "category_hint": "national"},
    {"name": "PIB Defence",      "url": "https://pib.gov.in/RssMain.aspx?ModId=6&Lang=1&Regid=10", "category_hint": "defence"},
    {"name": "PIB Finance",      "url": "https://pib.gov.in/RssMain.aspx?ModId=6&Lang=1&Regid=20", "category_hint": "banking_finance"},
    {"name": "RBI Press",        "url": "https://www.rbi.org.in/pressreleases_rss.xml",            "category_hint": "banking_finance"},
    {"name": "ISRO Updates",     "url": "https://www.isro.gov.in/rss.xml",                          "category_hint": "science_tech"},
]

# Keywords that signal exam-relevance (used for relevant_exams tagging)
EXAM_KEYWORDS = {
    "ssc_cgl":   ["ssc", "staff selection"],
    "upsc_cse":  ["upsc", "civil services", "ias", "ips"],
    "ibps_po":   ["ibps", "bank po", "banking"],
    "rrb_ntpc":  ["railway", "rrb", "ntpc"],
    "neet_ug":   ["neet", "medical entrance", "nta"],
    "jee_main":  ["jee", "engineering entrance"],
}

CATEGORY_KEYWORDS = {
    "defence":         ["army", "navy", "air force", "drdo", "missile test", "border dispute", "border security", "loc ", "armed forces"],
    "sports":          ["medal", "tournament", "olympics", "cricket", "match won"],
    "awards":          ["padma", "award", "honoured", "felicitated"],
    "appointments":    ["appointed", "took charge", "new chief", "named as"],
    "schemes":         ["yojana", "scheme launched", "pm-", "mission"],
    "economy":         ["gdp", "inflation", "rbi", "repo rate", "budget"],
    "environment":     ["climate", "wildlife", "forest", "pollution", "renewable"],
    "science_tech":    ["isro", "satellite", "launch", "technology", "ai", "research"],
    "banking_finance": ["bank", "rbi", "sebi", "ipo", "interest rate"],
    "international":   ["summit", "bilateral", "foreign minister", "un ", "g20"],
}


def categorize(text: str) -> str:
    """Simple keyword-based categorization — zero cost, no AI call needed
    for this step. Falls back to 'national' if nothing matches."""
    text_lower = text.lower()
    for category, keywords in CATEGORY_KEYWORDS.items():
        if any(kw in text_lower for kw in keywords):
            return category
    return "national"


def tag_relevant_exams(text: str) -> list:
    """Tags which exams this story is likely relevant for, based on
    keyword matching — zero cost."""
    text_lower = text.lower()
    matched = []
    for exam_id, keywords in EXAM_KEYWORDS.items():
        if any(kw in text_lower for kw in keywords):
            matched.append(exam_id)
    return matched


def simple_extractive_summary(text: str, max_sentences: int = 3) -> str:
    """Zero-cost fallback summarizer — no AI call. Takes the first
    N sentences. Used when no free-tier AI key is configured, so the
    pipeline NEVER fully blocks on AI availability."""
    sentences = re.split(r'(?<=[.!?])\s+', text.strip())
    summary = ' '.join(sentences[:max_sentences])
    return summary[:400]  # hard cap, keeps banner image text from overflowing


def ai_summarize(text: str, headline: str) -> str:
    """Tries free-tier Cerebras first, then Groq, both already used by
    the question generation pipeline (same env vars, zero new cost).
    Falls back to extractive summary if neither key is set or both fail.
    """
    cerebras_key = os.environ.get("CEREBRAS_API_KEY")
    groq_key = os.environ.get("GROQ_API_KEY")

    prompt = (
        f"Summarize this news for a competitive exam student's current "
        f"affairs note. Headline: {headline}\n\nText: {text[:1500]}\n\n"
        f"Write exactly 2-3 short sentences, factual, exam-relevant tone. "
        f"No preamble, just the summary."
    )

    if cerebras_key:
        try:
            resp = requests.post(
                "https://api.cerebras.ai/v1/chat/completions",
                headers={"Authorization": f"Bearer {cerebras_key}"},
                json={
                    "model": "llama3.1-8b",
                    "messages": [{"role": "user", "content": prompt}],
                    "max_tokens": 150,
                },
                timeout=20,
            )
            if resp.status_code == 200:
                return resp.json()["choices"][0]["message"]["content"].strip()
        except Exception as e:
            print(f"  Cerebras summarize failed, trying Groq: {e}")

    if groq_key:
        try:
            resp = requests.post(
                "https://api.groq.com/openai/v1/chat/completions",
                headers={"Authorization": f"Bearer {groq_key}"},
                json={
                    "model": "llama-3.1-8b-instant",
                    "messages": [{"role": "user", "content": prompt}],
                    "max_tokens": 150,
                },
                timeout=20,
            )
            if resp.status_code == 200:
                return resp.json()["choices"][0]["message"]["content"].strip()
        except Exception as e:
            print(f"  Groq summarize failed, using extractive fallback: {e}")

    return simple_extractive_summary(text)


def content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def fetch_feed(source: dict) -> list:
    """Fetch and parse one RSS feed. Returns list of raw entries.
    Never raises — logs and returns empty list on failure, so one
    broken feed never kills the whole run.

    FIX: fetches via requests (with a real browser User-Agent) first,
    then hands the raw bytes to feedparser — rather than letting
    feedparser fetch directly with no custom headers, which several
    government sites (PIB included) silently reject as bot traffic.
    """
    try:
        resp = requests.get(source["url"], headers=FEED_HEADERS, timeout=15)
        if resp.status_code != 200:
            print(f"  ⚠️  {source['name']}: HTTP {resp.status_code}, skipping")
            return []
        feed = feedparser.parse(resp.content)
        if not feed.entries:
            print(f"  ⚠️  {source['name']}: feed parsed but contained 0 entries")
            return []
        return feed.entries[:10]  # cap per-source to keep runs fast
    except requests.exceptions.Timeout:
        print(f"  ⚠️  {source['name']}: timed out, skipping")
        return []
    except Exception as e:
        print(f"  ⚠️  {source['name']}: error fetching — {e}")
        return []


def already_scraped(supabase_url: str, supabase_key: str, chash: str) -> bool:
    """Checks scrape_log to avoid duplicate inserts on re-runs."""
    try:
        resp = requests.get(
            f"{supabase_url}/rest/v1/scrape_log",
            headers={"apikey": supabase_key, "Authorization": f"Bearer {supabase_key}"},
            params={"content_hash": f"eq.{chash}", "select": "log_id", "limit": 1},
            timeout=10,
        )
        return resp.status_code == 200 and len(resp.json()) > 0
    except Exception:
        return False  # fail open — better a rare duplicate than a blocked pipeline


def log_scrape(supabase_url: str, supabase_key: str, url: str, chash: str, scrape_type: str, result: str, error: str = None):
    try:
        requests.post(
            f"{supabase_url}/rest/v1/scrape_log",
            headers={
                "apikey": supabase_key, "Authorization": f"Bearer {supabase_key}",
                "Content-Type": "application/json",
            },
            json={
                "source_url": url, "content_hash": chash,
                "scrape_type": scrape_type, "result": result, "error_detail": error,
            },
            timeout=10,
        )
    except Exception as e:
        print(f"  (non-fatal) scrape_log write failed: {e}")


def insert_current_affairs(supabase_url: str, supabase_key: str, item: dict) -> bool:
    try:
        resp = requests.post(
            f"{supabase_url}/rest/v1/current_affairs_feed",
            headers={
                "apikey": supabase_key, "Authorization": f"Bearer {supabase_key}",
                "Content-Type": "application/json", "Prefer": "return=minimal",
            },
            json=item,
            timeout=15,
        )
        if resp.status_code in (200, 201):
            return True
        # FIX: previously this branch returned False silently with zero
        # explanation. Now it always prints exactly what Supabase said,
        # so a rejected insert is never invisible again.
        print(f"  ❌ Insert rejected — HTTP {resp.status_code}")
        print(f"     Response: {resp.text[:500]}")
        return False
    except Exception as e:
        print(f"  ❌ Insert request failed (network/exception): {e}")
        return False


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--max-items", type=int, default=15)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    supabase_url = os.environ.get("SUPABASE_URL")
    supabase_key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY")

    if not args.dry_run and (not supabase_url or not supabase_key):
        print("❌ SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY must be set "
              "(or use --dry-run to test without writing).")
        sys.exit(1)

    # Sanity check: print a MASKED preview of what's actually loaded.
    # Catches the single most common failure mode — exporting the key
    # in one terminal tab, then running the script in a different tab
    # that never inherited it (export only applies to the current shell
    # session, not across tabs/new terminals).
    if not args.dry_run:
        masked_key = supabase_key[:8] + "..." + supabase_key[-4:] if len(supabase_key) > 15 else "(too short — looks wrong)"
        print(f"🔑 Using SUPABASE_URL: {supabase_url}")
        print(f"🔑 Using SUPABASE_SERVICE_ROLE_KEY: {masked_key}")
        print(f"   (If this doesn't look right, re-run: export SUPABASE_SERVICE_ROLE_KEY=\"...\")\n")

    print("═" * 60)
    print(f"  TRYIT CURRENT AFFAIRS SCRAPER — {datetime.now().isoformat()}")
    print("═" * 60)

    inserted = 0
    skipped = 0

    for source in RSS_SOURCES:
        if inserted >= args.max_items:
            break

        print(f"\n📡 Fetching: {source['name']}")
        entries = fetch_feed(source)
        print(f"   Found {len(entries)} entries")

        for entry in entries:
            if inserted >= args.max_items:
                break

            headline = getattr(entry, "title", "").strip()
            raw_text_html = getattr(entry, "summary", "") or getattr(entry, "description", "")
            raw_text = strip_html(raw_text_html)
            # FIX: categorize/tag/summarize now run on CLEANED text only —
            # this is what fixes the "border=0 HTML attribute matching
            # 'defence' keyword 'border'" bug from the first dry-run.
            link = getattr(entry, "link", "")

            if not headline or not raw_text:
                continue

            chash = content_hash(headline + raw_text[:200])

            if not args.dry_run and already_scraped(supabase_url, supabase_key, chash):
                skipped += 1
                continue

            category = categorize(headline + " " + raw_text)
            relevant_exams = tag_relevant_exams(headline + " " + raw_text)
            summary = ai_summarize(raw_text, headline)

            item = {
                "headline": headline[:200],
                "summary": summary,
                "category": category,
                "source_name": source["name"],
                "source_url": link,
                "relevant_exams": relevant_exams,
                "publish_date": str(date.today()),
            }

            print(f"   ✅ [{category}] {headline[:70]}...")

            if args.dry_run:
                print(f"      (dry-run, not inserted) summary: {summary[:100]}")
                inserted += 1
                continue

            if insert_current_affairs(supabase_url, supabase_key, item):
                log_scrape(supabase_url, supabase_key, link, chash, "current_affairs", "new_content")
                inserted += 1
            else:
                log_scrape(supabase_url, supabase_key, link, chash, "current_affairs", "error", "insert_failed")

            time.sleep(0.5)  # gentle on free-tier rate limits

    print("\n" + "═" * 60)
    print(f"  DONE — inserted {inserted}, skipped {skipped} duplicates")
    print("═" * 60)


if __name__ == "__main__":
    main()