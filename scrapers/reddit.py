"""Scrape Reddit discussions about Blinkit via the Pullpush API (public, no auth needed)."""
import sys
import os
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import requests
import config
from utils import write_jsonl

BASE_URL = "https://api.pullpush.io/reddit/search/{kind}/"
PER_SUBREDDIT_SIZE = 100


def _fetch(kind, subreddit, retries=3):
    params = {
        "q": config.REDDIT_SEARCH_TERM,
        "subreddit": subreddit,
        "size": PER_SUBREDDIT_SIZE,
        "sort": "desc",
    }
    for attempt in range(retries):
        resp = requests.get(BASE_URL.format(kind=kind), params=params, timeout=30)
        if resp.status_code == 429:
            time.sleep(15 * (attempt + 1))
            continue
        resp.raise_for_status()
        return resp.json().get("data", [])
    resp.raise_for_status()
    return []


def run():
    records = []
    seen_ids = set()

    for subreddit in config.REDDIT_SUBREDDITS:
        for kind in ("submission", "comment"):
            try:
                items = _fetch(kind, subreddit)
            except requests.RequestException as e:
                print(f"Skipping {kind}/{subreddit}: {e}")
                continue

            for item in items:
                item_id = item.get("id")
                if not item_id or item_id in seen_ids:
                    continue
                seen_ids.add(item_id)

                if kind == "submission":
                    text = " ".join(filter(None, [item.get("title"), item.get("selftext")]))
                else:
                    text = item.get("body") or ""

                if not text or text in ("[deleted]", "[removed]"):
                    continue

                records.append(
                    {
                        "id": f"reddit_{item_id}",
                        "source": "reddit",
                        "text": text,
                        "rating": None,
                        "date": str(item.get("created_utc")),
                        "url": f"https://reddit.com{item.get('permalink', '')}",
                        "product_context": config.PRODUCT_NAME,
                    }
                )
            time.sleep(3)  # be polite to a free community-run API (rate-limits aggressively)

    write_jsonl(records[: config.TARGET_ITEMS_PER_SOURCE * 2], os.path.join(os.path.dirname(__file__), "..", config.RAW_DIR, "reddit.jsonl"))


if __name__ == "__main__":
    run()
