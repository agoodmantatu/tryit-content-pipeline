#!/usr/bin/env python3
"""
TryIT — Diagnostic: Inspect SOF World's actual link structure
================================================================
One-off debugging script, NOT part of the regular pipeline.
Shows exactly what href values and page content we're actually
dealing with, so we can see why date extraction keeps returning None
instead of continuing to guess blind.

Usage:
  python diagnose_sof.py
"""
import requests
from bs4 import BeautifulSoup

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                  "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"
}

print("=" * 60)
print("STEP 1: Fetching https://sofworld.org homepage")
print("=" * 60)

resp = requests.get("https://sofworld.org", headers=HEADERS, timeout=15)
print(f"Status code: {resp.status_code}")
print(f"Page length: {len(resp.text)} chars\n")

soup = BeautifulSoup(resp.text, "html.parser")

print("=" * 60)
print("STEP 2: Finding all links containing 'exam date' or 'ico'/'iso' etc")
print("=" * 60)

matched_links = []
for link in soup.find_all("a"):
    text = link.get_text(strip=True)
    if text and ("exam date" in text.lower() or any(k in text.lower() for k in ["ico", "iso", "imo", "ieo", "icso"])):
        href = link.get("href", "")
        matched_links.append((text, href))
        print(f"\nLink text: {text!r}")
        print(f"  href: {href!r}")
        print(f"  Parent tag: <{link.parent.name if link.parent else 'none'}>")
        parent_text = link.parent.get_text(separator=" ", strip=True) if link.parent else ""
        print(f"  Parent full text (first 200 chars): {parent_text[:200]!r}")

if not matched_links:
    print("⚠️  No matching links found at all — page structure may have changed,")
    print("    or content is loaded via JavaScript (not in raw HTML).")
else:
    print(f"\n\nFound {len(matched_links)} matching links total.")

    print("\n" + "=" * 60)
    print("STEP 3: Following the FIRST link to inspect its actual page")
    print("=" * 60)

    first_text, first_href = matched_links[0]
    if first_href.startswith("http"):
        deep_url = first_href
    elif first_href.startswith("/"):
        deep_url = "https://sofworld.org" + first_href
    else:
        deep_url = "https://sofworld.org/" + first_href

    print(f"Following: {deep_url}")
    try:
        deep_resp = requests.get(deep_url, headers=HEADERS, timeout=15)
        print(f"Status code: {deep_resp.status_code}")
        deep_soup = BeautifulSoup(deep_resp.text, "html.parser")
        for tag in deep_soup(["script", "style"]):
            tag.decompose()
        visible = deep_soup.get_text(separator=" ", strip=True)
        print(f"\nFirst 1000 chars of visible page text:\n")
        print(visible[:1000])
    except Exception as e:
        print(f"❌ Failed to fetch linked page: {e}")

print("\n" + "=" * 60)
print("DONE — paste this entire output back for diagnosis")
print("=" * 60)
