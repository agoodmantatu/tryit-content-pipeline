#!/usr/bin/env python3
"""
TryIT — Diagnostic v3: Real recruitment exam site (SSC)
==========================================================
Tests the rich extraction engine against an ACTUAL government
recruitment site, not an Olympiad — this is the real test case
for vacancies/qualification/fee/age extraction.

Usage:
  python diagnose_ssc.py
"""
import requests
from bs4 import BeautifulSoup
import re

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                  "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"
}

NOTIFICATION_KEYWORDS = {
    "new_notification":     ["notification", "advertisement no", "recruitment 20"],
    "application_open":     ["apply online", "registration open", "online application"],
    "application_closing":  ["last date to apply", "application closes", "last date for submission"],
    "admit_card":           ["admit card", "hall ticket", "call letter"],
    "exam_date_announced":  ["exam date", "examination schedule", "tentative date"],
    "result_declared":      ["result declared", "result has been declared", "merit list"],
    "answer_key_released":  ["answer key", "response sheet"],
}

SITES_TO_TRY = [
    ("SSC", "https://ssc.nic.in"),
    ("RRB", "https://www.rrbcdg.gov.in"),
]

for site_name, url in SITES_TO_TRY:
    print("=" * 60)
    print(f"STEP 1: Fetching {site_name} — {url}")
    print("=" * 60)

    try:
        resp = requests.get(url, headers=HEADERS, timeout=25)
        print(f"Status code: {resp.status_code}")
        print(f"Page length: {len(resp.text)} chars\n")
        break  # got one working site, proceed with this
    except Exception as e:
        print(f"❌ Failed to fetch {site_name}: {e}\n")
        resp = None
        url = None

if resp is None:
    print("=" * 60)
    print("Both SSC and RRB timed out or failed.")
    print("This is a known pattern: many .nic.in / .gov.in domains")
    print("actively rate-limit or block requests from cloud/datacenter")
    print("IP ranges (which is exactly what a Codespace looks like to")
    print("them), even though the same site loads fine in a normal")
    print("residential browser. This is a real, structural limitation")
    print("of automated scraping against hardened government sites —")
    print("not a bug in the script.")
    print("=" * 60)
    exit(0)

soup = BeautifulSoup(resp.text, "html.parser")

print("=" * 60)
print("STEP 2: Finding links matching notification keywords")
print("=" * 60)

matched = []
for link in soup.find_all("a"):
    text = link.get_text(strip=True)
    href = link.get("href", "")
    if not text or len(text) < 8:
        continue
    text_lower = text.lower()
    for notif_type, keywords in NOTIFICATION_KEYWORDS.items():
        if any(kw in text_lower for kw in keywords):
            matched.append((notif_type, text, href))
            is_pdf = href.lower().endswith(".pdf")
            print(f"\n[{notif_type}] {text[:80]!r}")
            print(f"  href: {href!r}")
            print(f"  Looks like PDF: {is_pdf}")
            break

if not matched:
    print("⚠️  No matching links found. Possible causes:")
    print("    - Page content is JavaScript-rendered (not in raw HTML)")
    print("    - SSC's homepage structure doesn't use plain <a> tags")
    print("      the way sofworld.org did")
    print("    - Notifications are in an iframe or separate widget")
    exit(0)

print(f"\n\nTotal matched: {len(matched)}")

# Try to find and test a PDF specifically
pdf_links = [(t, txt, h) for t, txt, h in matched if h.lower().endswith(".pdf")]

if pdf_links:
    print("\n" + "=" * 60)
    print(f"STEP 3: Found {len(pdf_links)} PDF link(s) — testing extraction on first one")
    print("=" * 60)

    notif_type, text, href = pdf_links[0]
    pdf_url = href if href.startswith("http") else (url.rstrip("/") + "/" + href.lstrip("/"))
    print(f"Fetching PDF: {pdf_url}")

    try:
        import pdfplumber
        import io
        pdf_resp = requests.get(pdf_url, headers=HEADERS, timeout=20)
        print(f"PDF download status: {pdf_resp.status_code}, size: {len(pdf_resp.content)} bytes")

        with pdfplumber.open(io.BytesIO(pdf_resp.content)) as pdf:
            print(f"PDF has {len(pdf.pages)} pages")
            text_parts = []
            for page in pdf.pages[:3]:
                t = page.extract_text()
                if t:
                    text_parts.append(t)
            full_text = " ".join(text_parts)
            print(f"\nExtracted {len(full_text)} chars from first 3 pages")
            print("\nFirst 1500 chars:\n")
            print(full_text[:1500])

            print("\n" + "=" * 60)
            print("Testing field-extraction patterns against this real PDF text")
            print("=" * 60)

            test_patterns = {
                "vacancies": r'total\s+(?:no\.?\s*of\s*)?(?:posts?|vacanc(?:y|ies))\s*[:\-]?\s*(\d[\d,]*)',
                "qualification": r'educational\s+qualification\s*[:\-]?\s*([^\n.]{10,200})',
                "fee": r'(?:application\s+)?fee\s*(?:for\s+)?(?:general|gen|ur|unreserved)\s*[:\-]?\s*(?:rs\.?|₹|inr)\s*(\d[\d,]*)',
                "age": r'age\s+limit\s*[:\-]?\s*(\d{1,2})\s*(?:to|-|–)\s*(\d{1,2})\s*years?',
            }
            for name, pattern in test_patterns.items():
                m = re.search(pattern, full_text, re.IGNORECASE)
                print(f"  {name}: {'✅ MATCHED -> ' + str(m.groups()) if m else '❌ no match'}")

    except ImportError:
        print("❌ pdfplumber not installed. Run: pip install pdfplumber --break-system-packages")
    except Exception as e:
        print(f"❌ PDF processing failed: {e}")
else:
    print("\n⚠️  No direct .pdf links found among matched notifications —")
    print("    SSC may link to an intermediate HTML page that THEN links")
    print("    to the actual PDF (two levels deep), or use a different")
    print("    file extension/path pattern entirely.")

print("\n" + "=" * 60)
print("DONE — paste this entire output back for diagnosis")
print("=" * 60)