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
        # FIX: was truncating to 3000 chars, but confirmed via diagnostic
        # that sites like sofworld.org have heavy repeated navigation/menu
        # text (full ICSO/ISO/IMO/IEO/class-list boilerplate, repeated for
        # all 8 olympiad sections) BEFORE the actual date content — the
        # real date was sitting well beyond the old cutoff. Widened
        # generously to 40000 chars — still bounded (never the truly full
        # page on a pathologically huge site) but should comfortably
        # clear this site's heavy nav boilerplate.
        visible_text = soup.get_text(separator=" ", strip=True)[:40000]
        return extract_date(visible_text)
    except Exception:
        return None


# ═══════════════════════════════════════════════════════════════════════
# RICH FIELD EXTRACTION ENGINE
# Pulls the full real-world notification scenario: vacancies, eligibility,
# age limits, fees, multiple milestone dates — not just one date.
#
# HONEST LIMITATION: most large exams (SSC/UPSC/IBPS/RRB) publish their
# full notification as a PDF, not a webpage. This engine handles BOTH —
# downloads and extracts text from PDFs when the link points to one,
# falls back to HTML page text otherwise. Extraction quality genuinely
# varies by source formatting; every field is best-effort and degrades
# gracefully (missing field = NULL, never a crash).
# ═══════════════════════════════════════════════════════════════════════

def is_pdf_url(url: str) -> bool:
    return url.lower().endswith(".pdf") or "/pdf/" in url.lower()


def fetch_page_text(url: str, timeout: int = 15) -> tuple:
    """Returns (text, is_pdf) for either an HTML page or a PDF document.
    Tries PDF text extraction via pdfplumber if the URL looks like a PDF;
    falls back to treating it as HTML otherwise. Never raises — returns
    ('', False) on any failure so callers always get a safe value."""
    try:
        resp = requests.get(url, headers=HEADERS, timeout=timeout)
        if resp.status_code != 200:
            return "", False

        content_type = resp.headers.get("Content-Type", "").lower()
        looks_like_pdf = is_pdf_url(url) or "application/pdf" in content_type

        if looks_like_pdf:
            try:
                import pdfplumber
                import io
                with pdfplumber.open(io.BytesIO(resp.content)) as pdf:
                    text_parts = []
                    # Cap at first 8 pages — notification headers (vacancies,
                    # dates, fees, eligibility) are almost always in the
                    # opening pages; later pages are usually detailed
                    # syllabus/instructions we don't need for these fields.
                    for page in pdf.pages[:8]:
                        page_text = page.extract_text()
                        if page_text:
                            text_parts.append(page_text)
                    return " ".join(text_parts)[:50000], True
            except ImportError:
                print("  ⚠️  pdfplumber not installed — skipping PDF, run: "
                      "pip install pdfplumber --break-system-packages")
                return "", True
            except Exception as e:
                print(f"  ⚠️  PDF extraction failed: {e}")
                return "", True

        soup = BeautifulSoup(resp.text, "html.parser")
        for tag in soup(["script", "style"]):
            tag.decompose()
        return soup.get_text(separator=" ", strip=True)[:50000], False

    except Exception as e:
        print(f"  ⚠️  Failed to fetch {url}: {e}")
        return "", False


# Field-label patterns — covers the common phrasings Indian government
# notifications actually use. Each field tries several label variants
# since boards don't standardize wording.
FIELD_PATTERNS = {
    "total_posts": [
        r'total\s+(?:no\.?\s*of\s*)?(?:posts?|vacanc(?:y|ies))\s*[:\-]?\s*(\d[\d,]*)',
        r'(?:no\.?\s*of\s*)?vacanc(?:y|ies)\s*[:\-]?\s*(\d[\d,]*)',
        r'number\s+of\s+posts?\s*[:\-]?\s*(\d[\d,]*)',
    ],
    "qualification": [
        r'educational\s+qualification\s*[:\-]?\s*([^\n.]{10,200})',
        r'eligibility\s*[:\-]?\s*([^\n.]{10,200})',
        r'qualification\s+required\s*[:\-]?\s*([^\n.]{10,200})',
    ],
    "age_min_max": [
        r'age\s+limit\s*[:\-]?\s*(\d{1,2})\s*(?:to|-|–)\s*(\d{1,2})\s*years?',
        r'minimum\s+age\s*[:\-]?\s*(\d{1,2}).{0,40}?maximum\s+age\s*[:\-]?\s*(\d{1,2})',
    ],
    "fee_general": [
        r'(?:application\s+)?fee\s*(?:for\s+)?(?:general|gen|ur|unreserved)\s*[:\-]?\s*(?:rs\.?|₹|inr)\s*(\d[\d,]*)',
        r'(?:general|unreserved)\s+candidates?\s*[:\-]?\s*(?:rs\.?|₹|inr)\s*(\d[\d,]*)',
    ],
    "fee_reserved": [
        r'(?:application\s+)?fee\s*(?:for\s+)?(?:sc|st|obc|pwd|reserved)\s*[:\-]?\s*(?:rs\.?|₹|inr)\s*(\d[\d,]*)',
        r'(?:sc|st|pwd|reserved)\s+candidates?\s*[:\-]?\s*(?:rs\.?|₹|inr)\s*(\d[\d,]*)',
    ],
}

DATE_LABEL_PATTERNS = {
    "notification_date":   [r'(?:date\s+of\s+)?notification\s*[:\-]?\s*'],
    "application_start":   [r'(?:start(?:ing)?|commencement)\s+(?:date\s+)?(?:of\s+)?(?:online\s+)?application\s*[:\-]?\s*', r'application\s+(?:process\s+)?starts?\s*[:\-]?\s*'],
    "application_end":     [r'last\s+date\s+(?:for\s+|to\s+)?(?:submit|apply|application)\s*[:\-]?\s*', r'closing\s+date\s*[:\-]?\s*', r'application\s+(?:process\s+)?(?:ends?|closes?)\s*[:\-]?\s*'],
    "exam_date":           [r'(?:date\s+of\s+)?(?:written\s+)?exam(?:ination)?\s*[:\-]?\s*', r'tentative\s+(?:exam\s+)?date\s*[:\-]?\s*'],
    "admit_card_date":     [r'admit\s+card\s*[:\-]?\s*', r'hall\s+ticket\s*[:\-]?\s*'],
}


def extract_field(text: str, patterns: list, group: int = 1):
    """Tries each pattern in order, returns the first match's group(s).
    Returns None if nothing matches any pattern."""
    for pattern in patterns:
        m = re.search(pattern, text, re.IGNORECASE)
        if m:
            try:
                return m.group(group)
            except (IndexError, AttributeError):
                continue
    return None


def extract_rich_fields(text: str) -> dict:
    """The main extraction pass — pulls every field we can find from
    notification text (HTML or PDF-extracted). Every field is
    independently best-effort; a miss on one never blocks others.
    Returns a dict ready to merge into the database insert payload,
    plus an 'extraction_quality' summary."""
    result = {
        "total_posts": None, "qualification": None,
        "age_min": None, "age_max": None,
        "fee_general": None, "fee_reserved": None,
        "important_dates": {},
    }

    if not text:
        result["extraction_quality"] = "minimal"
        return result

    raw_posts = extract_field(text, FIELD_PATTERNS["total_posts"])
    if raw_posts:
        try:
            result["total_posts"] = int(raw_posts.replace(",", ""))
        except ValueError:
            pass

    raw_qual = extract_field(text, FIELD_PATTERNS["qualification"])
    if raw_qual:
        result["qualification"] = re.sub(r'\s+', ' ', raw_qual).strip()[:300]

    for pattern in FIELD_PATTERNS["age_min_max"]:
        m = re.search(pattern, text, re.IGNORECASE)
        if m:
            try:
                result["age_min"] = int(m.group(1))
                result["age_max"] = int(m.group(2))
                break
            except (ValueError, IndexError):
                continue

    raw_fee_gen = extract_field(text, FIELD_PATTERNS["fee_general"])
    if raw_fee_gen:
        try:
            result["fee_general"] = float(raw_fee_gen.replace(",", ""))
        except ValueError:
            pass

    raw_fee_res = extract_field(text, FIELD_PATTERNS["fee_reserved"])
    if raw_fee_res:
        try:
            result["fee_reserved"] = float(raw_fee_res.replace(",", ""))
        except ValueError:
            pass

    for date_key, label_patterns in DATE_LABEL_PATTERNS.items():
        for label_pattern in label_patterns:
            m = re.search(label_pattern, text, re.IGNORECASE)
            if m:
                window = text[m.end():m.end() + 60]
                found_date = extract_date(window)
                if found_date:
                    result["important_dates"][date_key] = found_date
                    break

    found_count = sum([
        result["total_posts"] is not None,
        result["qualification"] is not None,
        result["age_min"] is not None,
        result["fee_general"] is not None,
        len(result["important_dates"]) > 0,
    ])
    if found_count >= 4:
        result["extraction_quality"] = "full"
    elif found_count >= 1:
        result["extraction_quality"] = "partial"
    else:
        result["extraction_quality"] = "minimal"

    return result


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
                # FIX: previously only followed the link for
                # exam_date_announced type, just to find a date. Now
                # follows the link for ALL notification types (since
                # vacancies/qualification/fees matter just as much for
                # admit_card, application_open, result_declared etc —
                # not just date announcements), and extracts the FULL
                # rich field set in one pass: vacancies, qualification,
                # age limits, fees, AND multiple milestone dates.
                # Handles both HTML pages and PDFs automatically.
                rich = {
                    "total_posts": None, "qualification": None,
                    "age_min": None, "age_max": None,
                    "fee_general": None, "fee_reserved": None,
                    "important_dates": {}, "extraction_quality": "minimal",
                    "source_is_pdf": False,
                }
                final_date = homepage_date

                if href:
                    deep_url = make_absolute_url(base_url, href) if base_url else href
                    if deep_url.startswith("http"):
                        page_text, is_pdf = fetch_page_text(deep_url)
                        rich = extract_rich_fields(page_text)
                        rich["source_is_pdf"] = is_pdf
                        if not final_date:
                            # Prefer the most relevant date for this
                            # notification's own type, fall back to any
                            # date found at all
                            final_date = (
                                rich["important_dates"].get(
                                    "exam_date" if notif_type == "exam_date_announced"
                                    else "application_end" if notif_type in ("application_open", "application_closing")
                                    else "admit_card_date" if notif_type == "admit_card"
                                    else None
                                ) or next(iter(rich["important_dates"].values()), None)
                                or extract_date(page_text)
                                # FIX: was extract_date(page_text[:2000]) —
                                # a regression of the EXACT bug already
                                # fixed earlier (date sits at char 6098 on
                                # sofworld.org, confirmed via diagnostic).
                                # page_text itself is already bounded to
                                # 50000 chars by fetch_page_text(), so no
                                # further truncation needed here.
                            )
                        time.sleep(0.3)  # gentle, avoid hammering the target site

                found.append({
                    "notification_type": notif_type,
                    "title": text[:300],
                    "official_link": href,
                    "description": context,
                    "important_date": final_date,
                    "total_posts": rich["total_posts"],
                    "qualification": rich["qualification"],
                    "age_min": rich["age_min"],
                    "age_max": rich["age_max"],
                    "fee_general": rich["fee_general"],
                    "fee_reserved": rich["fee_reserved"],
                    "important_dates": rich["important_dates"],
                    "extraction_quality": rich["extraction_quality"],
                    "source_is_pdf": rich["source_is_pdf"],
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
                # Rich fields — every one nullable, extraction is best-effort
                "total_posts": notif.get("total_posts"),
                "qualification": notif.get("qualification"),
                "age_min": notif.get("age_min"),
                "age_max": notif.get("age_max"),
                "fee_general": notif.get("fee_general"),
                "fee_reserved": notif.get("fee_reserved"),
                "important_dates": notif.get("important_dates") or {},
                "extraction_quality": notif.get("extraction_quality", "minimal"),
                "source_is_pdf": notif.get("source_is_pdf", False),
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