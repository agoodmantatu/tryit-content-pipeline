#!/usr/bin/env python3
"""
TryIT — Exam Notification Scraper (ZERO COST)
================================================
Pulls official_website from your EXISTING exams table (already in
01_schema.sql) and checks each one for fresh notifications, admit
cards, results — using plain HTML parsing (BeautifulSoup), no paid
scraping API.

Every found notification is written with is_verified=FALSE — it
NEVER reaches students directly. An admin reviews and verifies via
the Admin Dashboard "Content Review Queue" before it's pushed. This
is the safety gate against scraper false-positives reaching real users.

Usage:
  python scrape_exam_notifications.py --max-exams 30
"""

import os
import sys
import re
import hashlib
import argparse
import time
from datetime import date, datetime

try:
    import requests
    from bs4 import BeautifulSoup
except ImportError:
    print("Missing dependency. Run: pip install requests beautifulsoup4 --break-system-packages")
    sys.exit(1)


# Keywords that signal a notification-worthy update on an exam board page
NOTIFICATION_KEYWORDS = {
    "new_notification":     ["notification", "advertisement no", "recruitment 20"],
    "application_open":     ["apply online", "registration open", "online application"],
    "application_closing":  ["last date to apply", "application closes", "last date for submission"],
    "admit_card":           ["admit card", "hall ticket", "call letter"],
    "exam_date_announced":  ["exam date", "examination schedule", "tentative date"],
    "result_declared":      ["result declared", "result has been declared", "merit list"],
    "answer_key_released":  ["answer key", "response sheet"],
    "interview_call":       ["interview call letter", "shortlisted for interview"],
}

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                  "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"
}


def content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def fetch_exams_to_check(supabase_url: str, supabase_key: str, limit: int) -> list:
    """Pulls real exams with a non-null official_website from your
    EXISTING exams table — no new exam list needed, reuses what's
    already there."""
    try:
        resp = requests.get(
            f"{supabase_url}/rest/v1/exams",
            headers={"apikey": supabase_key, "Authorization": f"Bearer {supabase_key}"},
            params={
                "select": "exam_id,exam_name,official_website",
                "official_website": "not.is.null",
                "is_active": "eq.true",
                "limit": str(limit),
            },
            timeout=15,
        )
        if resp.status_code == 200:
            return resp.json()
        # FIX: previously silent on non-200 — same bug class as the
        # insert function. Now always prints what actually happened.
        print(f"❌ Failed to fetch exams list — HTTP {resp.status_code}")
        print(f"   Response: {resp.text[:500]}")
    except Exception as e:
        print(f"❌ Failed to fetch exams list (exception): {e}")
    return []


def extract_nearby_context(link, max_chars: int = 220) -> str:
    """Tries to find real descriptive text near a matched notification
    link — government exam board pages often put a date or short note
    right next to/below the link itself, even if the link text alone
    is just a short title. This is what gives each card REAL varied
    content instead of every single one collapsing to the same
    generic filler sentence.

    Tries, in order: the link's own parent element's text, then the
    very next sibling element's text. Returns '' if nothing useful
    found — caller falls back gracefully, never breaks.
    """
    try:
        parent = link.parent
        if parent:
            parent_text = parent.get_text(separator=" ", strip=True)
            link_text = link.get_text(strip=True)
            # Only useful if parent has MORE text than just the link itself
            if parent_text and len(parent_text) > len(link_text) + 15:
                extra = parent_text.replace(link_text, "", 1).strip(" -–|:")
                if extra:
                    return extra[:max_chars]

        next_sibling = link.find_next_sibling()
        if next_sibling:
            sib_text = next_sibling.get_text(separator=" ", strip=True)
            if sib_text and len(sib_text) > 10:
                return sib_text[:max_chars]
    except Exception:
        pass
    return ""


MONTHS = {
    "january":1,"february":2,"march":3,"april":4,"may":5,"june":6,
    "july":7,"august":8,"september":9,"october":10,"november":11,"december":12,
    "jan":1,"feb":2,"mar":3,"apr":4,"jun":6,"jul":7,"aug":8,
    "sep":9,"sept":9,"oct":10,"nov":11,"dec":12,
}


def extract_date(text: str):
    """Searches notification text for an actual date and returns it as
    an ISO date string (YYYY-MM-DD), or None if nothing found.

    This is the real fix for 'exam_date_announced' notifications that
    were correctly CLASSIFIED but never had an actual date VALUE
    captured — the card said 'Exam Date' with nothing underneath it.

    Handles the common formats seen on Indian government/exam sites:
      "25 July 2026" / "25th July 2026"
      "July 25, 2026"
      "25/07/2026" or "25-07-2026"
    No new dependency needed — pure regex, stdlib only.
    """
    if not text:
        return None

    # Pattern 1: "25 July 2026" or "25th July 2026" or "25 th July 2026"
    # FIX: real-world text found on sofworld.org has a SPACE between the
    # day number and ordinal suffix ("24 th September 2026", not
    # "24th September 2026") — \s* allows zero or more spaces there.
    m = re.search(r'\b(\d{1,2})\s*(?:st|nd|rd|th)?\s+(' + '|'.join(MONTHS.keys()) + r')\s+(\d{4})\b', text, re.IGNORECASE)
    if m:
        day, month_name, year = m.groups()
        month = MONTHS[month_name.lower()]
        try:
            return date(int(year), month, int(day)).isoformat()
        except ValueError:
            pass

    # Pattern 2: "July 25, 2026" or "July 25 2026"
    m = re.search(r'\b(' + '|'.join(MONTHS.keys()) + r')\s+(\d{1,2}),?\s+(\d{4})\b', text, re.IGNORECASE)
    if m:
        month_name, day, year = m.groups()
        month = MONTHS[month_name.lower()]
        try:
            return date(int(year), month, int(day)).isoformat()
        except ValueError:
            pass

    # Pattern 3: numeric DD/MM/YYYY or DD-MM-YYYY (Indian date order)
    m = re.search(r'\b(\d{1,2})[/-](\d{1,2})[/-](\d{4})\b', text)
    if m:
        day, month, year = m.groups()
        try:
            return date(int(year), int(month), int(day)).isoformat()
        except ValueError:
            pass

    return None


def fetch_date_from_linked_page(url: str, timeout: int = 8):
    """When no date is found near the link on the homepage itself
    (confirmed real-world case: sofworld.org's homepage links have
    no nearby date text at all — the date only exists on each
    notification's own page), this follows the link ONE level deep
    and searches that page's visible text for a date pattern.

    Deliberately conservative:
      - Short timeout (8s) so one slow page never stalls the whole run
      - Only reads the first 3000 chars of visible text (date is
        almost always near the top of a notification page)
      - Any failure (timeout, 404, parse error) returns None silently —
        this is a best-effort enhancement, never a hard requirement
    """
    try:
        resp = requests.get(url, headers=HEADERS, timeout=timeout)
        if resp.status_code != 200:
            return None
        soup = BeautifulSoup(resp.text, "html.parser")
        # Strip script/style tags so we don't false-match dates inside JS
        for tag in soup(["script", "style"]):
            tag.decompose()
        visible_text = soup.get_text(separator=" ", strip=True)[:3000]
        return extract_date(visible_text)
    except Exception:
        return None


def scan_page_for_notifications(html: str, exam_name: str, base_url: str = "") -> list:
    """Plain HTML link-scanning — zero cost, no API. Looks for anchor
    tags whose text matches notification keywords, common pattern on
    Indian government exam board sites (SSC, IBPS, RRB, UPSC etc all
    list notifications as plain <a> links on their homepage).

    Now also captures real nearby context text per link (see
    extract_nearby_context) so each notification gets a genuinely
    different, real description — not the same generic filler line
    repeated on every card.
    """
    soup = BeautifulSoup(html, "html.parser")
    found = []

    for link in soup.find_all("a"):
        text = link.get_text(strip=True)
        href = link.get("href", "")

        if not text or len(text) < 10:
            continue

        text_lower = text.lower()

        for notif_type, keywords in NOTIFICATION_KEYWORDS.items():
            if any(kw in text_lower for kw in keywords):
                context = extract_nearby_context(link)
                homepage_date = extract_date(text + " " + (context or ""))

                # FIX: when nothing found on the homepage itself, follow
                # the actual link one level deep — confirmed necessary
                # for sites like sofworld.org where dates live only on
                # each notification's own page. Limited to
                # exam_date_announced specifically to keep extra HTTP
                # requests minimal (not following every single link type).
                final_date = homepage_date
                if not final_date and notif_type == "exam_date_announced" and href:
                    deep_url = make_absolute_url(base_url, href) if base_url else href
                    if deep_url.startswith("http"):
                        final_date = fetch_date_from_linked_page(deep_url)
                        time.sleep(0.3)  # gentle, avoid hammering the target site

                found.append({
                    "notification_type": notif_type,
                    "title": text[:300],
                    "official_link": href,
                    "description": context,
                    "important_date": final_date,
                })
                break  # one type per link, avoid double-matching

    return found[:5]  # cap per-exam, avoid flooding review queue from one noisy page


def already_scraped(supabase_url: str, supabase_key: str, chash: str) -> bool:
    try:
        resp = requests.get(
            f"{supabase_url}/rest/v1/scrape_log",
            headers={"apikey": supabase_key, "Authorization": f"Bearer {supabase_key}"},
            params={"content_hash": f"eq.{chash}", "select": "log_id", "limit": 1},
            timeout=10,
        )
        return resp.status_code == 200 and len(resp.json()) > 0
    except Exception:
        return False


def log_scrape(supabase_url: str, supabase_key: str, url: str, chash: str, result: str, error: str = None):
    try:
        requests.post(
            f"{supabase_url}/rest/v1/scrape_log",
            headers={
                "apikey": supabase_key, "Authorization": f"Bearer {supabase_key}",
                "Content-Type": "application/json",
            },
            json={
                "source_url": url, "content_hash": chash,
                "scrape_type": "exam_notification", "result": result, "error_detail": error,
            },
            timeout=10,
        )
    except Exception:
        pass


def insert_notification(supabase_url: str, supabase_key: str, item: dict) -> bool:
    try:
        resp = requests.post(
            f"{supabase_url}/rest/v1/exam_notifications",
            headers={
                "apikey": supabase_key, "Authorization": f"Bearer {supabase_key}",
                "Content-Type": "application/json", "Prefer": "return=minimal",
            },
            json=item,
            timeout=15,
        )
        return resp.status_code in (200, 201)
    except Exception as e:
        print(f"  ❌ Insert failed: {e}")
        return False


def make_absolute_url(base_url: str, href: str) -> str:
    if href.startswith("http"):
        return href
    if href.startswith("/"):
        # crude but sufficient join — strips path after domain
        m = re.match(r'(https?://[^/]+)', base_url)
        return (m.group(1) if m else base_url) + href
    return base_url.rstrip("/") + "/" + href.lstrip("/")


def normalize_url(url: str) -> str:
    """Many rows in exams.official_website were stored without a
    scheme (e.g. 'sainikschool.edu.in' instead of
    'https://sainikschool.edu.in') — requests can't connect without
    one. This fixes that at the source rather than failing on every
    such row."""
    url = url.strip()
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    return url


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--max-exams", type=int, default=30)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    supabase_url = os.environ.get("SUPABASE_URL")
    supabase_key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY")

    if not args.dry_run and (not supabase_url or not supabase_key):
        print("❌ SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY must be set "
              "(or use --dry-run).")
        sys.exit(1)

    if not args.dry_run:
        masked_key = supabase_key[:8] + "..." + supabase_key[-4:] if len(supabase_key) > 15 else "(too short — looks wrong)"
        print(f"🔑 Using SUPABASE_URL: {supabase_url}")
        print(f"🔑 Using SUPABASE_SERVICE_ROLE_KEY: {masked_key}\n")

    print("═" * 60)
    print(f"  TRYIT EXAM NOTIFICATION SCRAPER — {datetime.now().isoformat()}")
    print("═" * 60)

    exams = fetch_exams_to_check(supabase_url, supabase_key, args.max_exams) if not args.dry_run else [
        {"exam_id": "demo_exam", "exam_name": "Demo Exam", "official_website": "https://example.com"}
    ]

    print(f"\n📋 Checking {len(exams)} exam official websites...\n")

    total_found = 0
    total_skipped = 0
    total_errors = 0

    for exam in exams:
        exam_id = exam["exam_id"]
        exam_name = exam["exam_name"]
        url = normalize_url(exam["official_website"])

        print(f"🔍 {exam_name} ({url})")

        try:
            resp = requests.get(url, headers=HEADERS, timeout=15)
            if resp.status_code != 200:
                print(f"   ⚠️  HTTP {resp.status_code}, skipping")
                total_errors += 1
                continue
        except Exception as e:
            print(f"   ⚠️  Unreachable: {e}")
            total_errors += 1
            if not args.dry_run:
                log_scrape(supabase_url, supabase_key, url, content_hash(url), "error", str(e))
            continue

        notifications = scan_page_for_notifications(resp.text, exam_name, base_url=url)

        if not notifications:
            print(f"   (no matching notifications found)")
            continue

        for notif in notifications:
            chash = content_hash(exam_id + notif["title"])

            if not args.dry_run and already_scraped(supabase_url, supabase_key, chash):
                total_skipped += 1
                continue

            item = {
                "exam_id": exam_id,
                "exam_name_raw": exam_name,
                "notification_type": notif["notification_type"],
                "title": notif["title"],
                "description": notif.get("description") or None,
                "important_date": notif.get("important_date"),
                "official_link": make_absolute_url(url, notif["official_link"]),
                "source_site": url,
                "is_verified": False,  # ALWAYS false from scraper — admin gate
            }

            print(f"   ✅ [{notif['notification_type']}] {notif['title'][:60]}...")

            if args.dry_run:
                total_found += 1
                continue

            if insert_notification(supabase_url, supabase_key, item):
                log_scrape(supabase_url, supabase_key, url, chash, "new_content")
                total_found += 1
            else:
                log_scrape(supabase_url, supabase_key, url, chash, "error", "insert_failed")

        time.sleep(1)  # be a polite scraper, avoid hammering govt sites

    print("\n" + "═" * 60)
    print(f"  DONE — found {total_found} new notifications, "
          f"{total_skipped} duplicates skipped, {total_errors} sites unreachable")
    print(f"  ⚠️  All {total_found} new items are UNVERIFIED — review in")
    print(f"      Admin Dashboard before they reach students.")
    print("═" * 60)


if __name__ == "__main__":
    main()