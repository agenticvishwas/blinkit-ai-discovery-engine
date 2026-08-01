"""Scrape individual MouthShut Blinkit review pages (static, server-rendered) via requests+bs4.

Note: MouthShut's listing page renders its review list client-side and can't be
scraped with plain requests. Individual /review/blinkit-review-<slug> permalinks
are server-rendered, so this scrapes those directly (URLs in config.PRODUCT_REVIEW_URLS).
"""
import sys
import os
import re
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import requests
from bs4 import BeautifulSoup
import config
from utils import write_jsonl

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120 Safari/537.36"
}


def _parse_review(url, html):
    soup = BeautifulSoup(html, "html.parser")

    title_tag = soup.find("title")
    title = ""
    if title_tag:
        title = re.split(r"\s*-\s*BLINKIT Review", title_tag.get_text(strip=True), flags=re.IGNORECASE)[0].strip()

    body_div = soup.find("div", class_="rev-main-content")
    body = body_div.get_text(separator=" ", strip=True) if body_div else ""

    rating = None
    rating_container = soup.find(id=re.compile("litMemRating"))
    if rating_container:
        rated = rating_container.find_all("i", class_="rated-star")
        if rated:
            rating = len(rated)

    date_span = soup.find("span", class_="review-date")
    date = date_span.get_text(strip=True) if date_span else ""

    text = " ".join(filter(None, [title, body]))
    if not text:
        return None

    return {
        "id": f"mouthshut_{url.rstrip('/').split('/')[-1]}",
        "source": "product_reviews",
        "text": text,
        "rating": rating,
        "date": date,
        "url": url,
        "product_context": config.PRODUCT_NAME,
    }


def run():
    records = []
    for url in config.PRODUCT_REVIEW_URLS:
        try:
            resp = requests.get(url, headers=HEADERS, timeout=20)
            resp.raise_for_status()
        except requests.RequestException as e:
            print(f"Skipping {url}: {e}")
            continue

        record = _parse_review(url, resp.text)
        if record:
            records.append(record)
        else:
            print(f"No review content found at {url}")

        time.sleep(1.5)  # polite delay between requests

    write_jsonl(records, os.path.join(os.path.dirname(__file__), "..", config.RAW_DIR, "product_reviews.jsonl"))


if __name__ == "__main__":
    run()
