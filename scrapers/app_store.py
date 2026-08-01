"""Scrape Blinkit App Store reviews via Apple's public customer-reviews RSS feed (no auth).

Note: the India ('in') storefront feed returns zero entries for this app (a real,
observed API limitation, not a bug) even though the India storefront listing itself
exists. Reviews about Blinkit do appear under the 'us' storefront feed (evidently
written by users while roaming/VPN'd, or an Apple indexing quirk) and are genuinely
about the product (delivery, produce freshness, etc.) — so this pulls from
APP_STORE_COUNTRIES instead of assuming the India storefront.
"""
import sys
import os
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import requests
import config
from utils import write_jsonl

APP_STORE_ID = "960335206"  # Blinkit: Groceries & more (com.grofers.consumer), via itunes.apple.com/search
FEED_URL = "https://itunes.apple.com/{country}/rss/customerreviews/page={page}/id={app_id}/sortby=mostrecent/json"
HEADERS = {"User-Agent": "Mozilla/5.0"}
MAX_PAGES = 5  # ~50 reviews/page


def run():
    records = []
    seen_ids = set()

    for country in config.APP_STORE_COUNTRIES:
        for page in range(1, MAX_PAGES + 1):
            if len(records) >= config.TARGET_ITEMS_PER_SOURCE:
                break
            url = FEED_URL.format(country=country, page=page, app_id=APP_STORE_ID)
            try:
                resp = requests.get(url, headers=HEADERS, timeout=20)
                resp.raise_for_status()
                entries = resp.json().get("feed", {}).get("entry", [])
            except (requests.RequestException, ValueError) as e:
                print(f"Skipping {country} page {page}: {e}")
                continue

            if not entries:
                break  # no more pages for this storefront

            for entry in entries:
                if "im:rating" not in entry:
                    continue  # not a review (e.g. app metadata entry)
                entry_id = entry.get("id", {}).get("label")
                if not entry_id or entry_id in seen_ids:
                    continue
                seen_ids.add(entry_id)

                title = entry.get("title", {}).get("label", "")
                body = entry.get("content", {}).get("label", "")
                text = " ".join(filter(None, [title, body]))

                records.append(
                    {
                        "id": f"appstore_{entry_id}",
                        "source": "app_store",
                        "text": text,
                        "rating": int(entry["im:rating"]["label"]) if entry["im:rating"].get("label") else None,
                        "date": entry.get("updated", {}).get("label", ""),
                        "url": f"https://apps.apple.com/{country}/app/id{APP_STORE_ID}",
                        "product_context": config.PRODUCT_NAME,
                    }
                )
            time.sleep(0.5)

    write_jsonl(records[: config.TARGET_ITEMS_PER_SOURCE], os.path.join(os.path.dirname(__file__), "..", config.RAW_DIR, "app_store.jsonl"))


if __name__ == "__main__":
    run()
