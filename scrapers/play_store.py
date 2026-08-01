"""Scrape Blinkit Play Store reviews via google-play-scraper (no auth needed)."""
import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from google_play_scraper import Sort, reviews
import config
from utils import write_jsonl


def run():
    raw_reviews, _ = reviews(
        config.PLAY_STORE_APP_ID,
        lang="en",
        country="in",
        sort=Sort.NEWEST,
        count=config.TARGET_ITEMS_PER_SOURCE,
    )

    records = []
    for r in raw_reviews:
        records.append(
            {
                "id": f"play_{r['reviewId']}",
                "source": "play_store",
                "text": r.get("content") or "",
                "rating": r.get("score"),
                "date": str(r.get("at")),
                "url": f"https://play.google.com/store/apps/details?id={config.PLAY_STORE_APP_ID}",
                "product_context": config.PRODUCT_NAME,
            }
        )

    write_jsonl(records, os.path.join(os.path.dirname(__file__), "..", config.RAW_DIR, "play_store.jsonl"))


if __name__ == "__main__":
    run()
