"""Stage 3a: open coding — per-item tag extraction via Claude Haiku.

Cheap, high-volume pass: for each review/post, extract a handful of short
behavioral tags (not just sentiment) using Anthropic tool-use so output is
structured JSON, not parsed free text. Supports --sample N for a cheap
sanity-check run before spending on the full corpus.
"""
import sys
import os
import json
import argparse
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from dotenv import load_dotenv
import anthropic
import config
from utils import read_jsonl, write_jsonl, path_for

load_dotenv(os.path.join(os.path.dirname(__file__), "..", ".env"))

MODEL = "claude-haiku-4-5-20251001"

TAG_TOOL = {
    "name": "record_tags",
    "description": "Record open-coding tags for a single piece of user feedback about a quick-commerce app.",
    "input_schema": {
        "type": "object",
        "properties": {
            "tags": {
                "type": "array",
                "items": {"type": "string"},
                "description": (
                    "3-6 short kebab-case behavioral/thematic tags, e.g. "
                    "'repeat-buying', 'trust-in-new-category', 'delivery-speed', "
                    "'discovered-via-app-banner', 'price-sensitivity', 'habit-driven'. "
                    "Prefer specific behavioral signals over generic sentiment words."
                ),
            },
            "sentiment": {
                "type": "string",
                "enum": ["positive", "negative", "neutral", "mixed"],
            },
            "mentions_category_exploration": {
                "type": "boolean",
                "description": "True if the text discusses trying, avoiding, or discovering a NEW product category (not just repeat purchase of a familiar one).",
            },
        },
        "required": ["tags", "sentiment", "mentions_category_exploration"],
    },
}

SYSTEM_PROMPT = (
    "You are a qualitative research coder analyzing user feedback about Blinkit, "
    "a quick-commerce grocery delivery app, for a product growth study. The study "
    "focuses on repeat-category buying habits, barriers to trying new categories, "
    "product discovery, and unmet needs. Read the feedback and call record_tags with "
    "concise, specific behavioral tags grounded only in what the text actually says. "
    "Do not invent details not present in the text."
)


def _tag_one(client, record, retries=3):
    for attempt in range(retries):
        try:
            resp = client.messages.create(
                model=MODEL,
                max_tokens=300,
                system=SYSTEM_PROMPT,
                tools=[TAG_TOOL],
                tool_choice={"type": "tool", "name": "record_tags"},
                messages=[
                    {
                        "role": "user",
                        "content": f"Source: {record['source']}\nRating: {record.get('rating')}\nText: {record['text'][:1500]}",
                    }
                ],
            )
            for block in resp.content:
                if block.type == "tool_use":
                    return block.input
        except anthropic.RateLimitError:
            time.sleep(5 * (attempt + 1))
        except anthropic.APIError as e:
            print(f"API error on {record['id']}: {e}")
            return None
    return None


def run(sample=None, source=None):
    base = os.path.join(os.path.dirname(__file__), "..")
    corpus = read_jsonl(os.path.join(base, config.PROCESSED_DIR, "corpus.jsonl"))
    if source:
        corpus = [r for r in corpus if r["source"] == source]
    if sample:
        corpus = corpus[:sample]

    client = anthropic.Anthropic()
    tagged = []
    for i, record in enumerate(corpus):
        result = _tag_one(client, record)
        if result is None:
            continue
        tagged.append({**record, **result})
        if (i + 1) % 25 == 0:
            print(f"Tagged {i + 1}/{len(corpus)}")

    print(f"Tagged {len(tagged)}/{len(corpus)} records")
    out_path = path_for(base, "tags", source, sample=bool(sample))
    write_jsonl(tagged, out_path)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--sample", type=int, default=None, help="Only tag the first N records (sanity check).")
    parser.add_argument("--source", choices=config.SOURCES, default=None, help="Scope to a single source instead of the full corpus.")
    args = parser.parse_args()
    run(sample=args.sample, source=args.source)
