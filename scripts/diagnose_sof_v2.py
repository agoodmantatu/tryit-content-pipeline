#!/usr/bin/env python3
"""
TryIT — Diagnostic v2: Inspect the ACTUAL exam-dates subpage directly
=========================================================================
The first diagnostic accidentally followed an irrelevant "Advisory
Committee" link due to a loose keyword match. This one goes straight
to a CONFIRMED real exam-dates page found in that previous output.
"""
import requests
from bs4 import BeautifulSoup

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                  "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"
}

# Confirmed real URL from the previous diagnostic's raw output —
# this is genuinely the "SOF ICSO Exam Dates" page, not a guess.
url = "https://sofworld.org/icso/about-icso-exam/sof-icso-exam-dates"

print("=" * 60)
print(f"Fetching: {url}")
print("=" * 60)

resp = requests.get(url, headers=HEADERS, timeout=15)
print(f"Status code: {resp.status_code}")
print(f"Page length: {len(resp.text)} chars\n")

soup = BeautifulSoup(resp.text, "html.parser")
for tag in soup(["script", "style"]):
    tag.decompose()

visible = soup.get_text(separator=" ", strip=True)

print("First 2000 chars of visible page text:\n")
print(visible[:2000])

print("\n\n" + "=" * 60)
print("Searching specifically for anything date-shaped in the full text")
print("=" * 60)
import re
for m in re.finditer(r'.{30}(20\d{2}).{30}', visible):
    print(f"...{m.group(0)}...")

print("\n" + "=" * 60)
print("EXACT POSITION CHECK — where does 'DATE ONE' sit in the text?")
print("=" * 60)
idx = visible.find("DATE ONE")
if idx >= 0:
    print(f"'DATE ONE' found at character position: {idx}")
    print(f"Total visible text length: {len(visible)} chars")
    print(f"Would a 40000-char truncation limit reach it? {'YES' if idx < 40000 else 'NO — need to go higher'}")
else:
    print("'DATE ONE' not found in visible text at all on this run "
          "(page content may have updated since the last check).")

print("\n" + "=" * 60)
print("DONE — paste this entire output back for diagnosis")
print("=" * 60)