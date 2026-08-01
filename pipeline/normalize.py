"""Stage 2: merge raw sources into one cleaned corpus.

Steps: unify schema, convert dates, strip PII-ish tokens/removed-content
markers, drop low-signal/short text, drop non-English text, dedupe.
"""
import sys
import os
import re
import datetime
import hashlib

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from langdetect import detect, LangDetectException
import config
from utils import read_jsonl, write_jsonl

RAW_SOURCES = config.SOURCES
MIN_CHARS = 20
MIN_WORDS = 4

EMAIL_RE = re.compile(r"\S+@\S+\.\S+")
URL_RE = re.compile(r"https?://\S+")
REMOVED_RE = re.compile(r"\[(deleted|removed)\]", re.IGNORECASE)


def _clean_text(text):
    text = REMOVED_RE.sub("", text)
    text = EMAIL_RE.sub("[email]", text)
    text = URL_RE.sub("[link]", text)
    return re.sub(r"\s+", " ", text).strip()


def _normalize_date(source, date_str):
    if source == "reddit":
        try:
            return datetime.datetime.fromtimestamp(float(date_str), tz=datetime.timezone.utc).isoformat()
        except (ValueError, TypeError):
            return date_str
    return date_str


def _is_english(text):
    if len(text) < 15:
        return True  # too short for reliable langdetect; don't discard
    try:
        return detect(text) == "en"
    except LangDetectException:
        return True


def run():
    base = os.path.join(os.path.dirname(__file__), "..")
    all_records = []
    for source in RAW_SOURCES:
        path = os.path.join(base, config.RAW_DIR, f"{source}.jsonl")
        if not os.path.exists(path):
            print(f"Missing raw file, skipping: {path}")
            continue
        all_records.extend(read_jsonl(path))

    seen_hashes = set()
    cleaned = []
    dropped_short = 0
    dropped_lang = 0
    dropped_dup = 0

    for r in all_records:
        text = _clean_text(r.get("text") or "")
        if len(text) < MIN_CHARS or len(text.split()) < MIN_WORDS:
            dropped_short += 1
            continue
        if not _is_english(text):
            dropped_lang += 1
            continue

        dedup_key = hashlib.md5(text.lower().strip()[:200].encode("utf-8")).hexdigest()
        if dedup_key in seen_hashes:
            dropped_dup += 1
            continue
        seen_hashes.add(dedup_key)

        cleaned.append(
            {
                "id": r["id"],
                "source": r["source"],
                "text": text,
                "rating": r.get("rating"),
                "date": _normalize_date(r["source"], r.get("date")),
                "url": r.get("url"),
                "product_context": r.get("product_context"),
            }
        )

    print(
        f"Input: {len(all_records)} | dropped_short={dropped_short} "
        f"dropped_lang={dropped_lang} dropped_dup={dropped_dup} | Output: {len(cleaned)}"
    )
    write_jsonl(cleaned, os.path.join(base, config.PROCESSED_DIR, "corpus.jsonl"))


if __name__ == "__main__":
    run()
