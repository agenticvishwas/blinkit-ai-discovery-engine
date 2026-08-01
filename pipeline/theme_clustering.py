"""Stage 3b: axial coding — cluster the open-coding tag vocabulary into named
themes using local embeddings (free, no extra API), then label each cluster
and map it to one of the 8 guiding research questions via a single cheap
Claude call per cluster (not per item).
"""
import sys
import os
import json
import argparse
from collections import Counter, defaultdict

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import numpy as np
from sentence_transformers import SentenceTransformer
import hdbscan
from dotenv import load_dotenv
import anthropic
import config
from utils import read_jsonl, path_for

load_dotenv(os.path.join(os.path.dirname(__file__), "..", ".env"))

MODEL = "claude-haiku-4-5-20251001"
EMBED_MODEL = "all-MiniLM-L6-v2"
MIN_CLUSTER_SIZE = 3

LABEL_TOOL = {
    "name": "label_theme",
    "description": "Name and classify a cluster of related behavioral tags from user feedback coding.",
    "input_schema": {
        "type": "object",
        "properties": {
            "theme_name": {"type": "string", "description": "Short human-readable theme name, 2-6 words."},
            "description": {"type": "string", "description": "One-sentence description of what this theme captures."},
            "research_question_index": {
                "type": "integer",
                "description": "Index (0-7) of the single best-matching research question this theme addresses.",
            },
        },
        "required": ["theme_name", "description", "research_question_index"],
    },
}


def _label_cluster(client, tags_with_freq, example_texts):
    questions_block = "\n".join(f"{i}: {q}" for i, q in enumerate(config.RESEARCH_QUESTIONS))
    tags_block = ", ".join(f"{t} ({c})" for t, c in tags_with_freq[:15])
    examples_block = "\n".join(f"- {t[:200]}" for t in example_texts[:4])

    resp = client.messages.create(
        model=MODEL,
        max_tokens=300,
        system=(
            "You are a qualitative research analyst naming a cluster of related tags "
            "produced from open-coding user feedback about Blinkit (quick-commerce app)."
        ),
        tools=[LABEL_TOOL],
        tool_choice={"type": "tool", "name": "label_theme"},
        messages=[
            {
                "role": "user",
                "content": (
                    f"Research questions:\n{questions_block}\n\n"
                    f"Cluster tags (tag, frequency): {tags_block}\n\n"
                    f"Example quotes from items carrying these tags:\n{examples_block}\n\n"
                    "Name this theme and pick the single best-matching research question index."
                ),
            }
        ],
    )
    for block in resp.content:
        if block.type == "tool_use":
            return block.input
    return None


def run(source=None, from_sample=False):
    base = os.path.join(os.path.dirname(__file__), "..")
    tagged = read_jsonl(path_for(base, "tags", source, sample=from_sample))

    tag_to_items = defaultdict(list)
    tag_freq = Counter()
    for record in tagged:
        for tag in record.get("tags", []):
            tag_to_items[tag].append(record["id"])
            tag_freq[tag] += 1

    unique_tags = list(tag_to_items.keys())
    print(f"{len(unique_tags)} unique tags across {len(tagged)} tagged items")

    embedder = SentenceTransformer(EMBED_MODEL)
    embeddings = embedder.encode(unique_tags, normalize_embeddings=True)

    clusterer = hdbscan.HDBSCAN(min_cluster_size=MIN_CLUSTER_SIZE, metric="euclidean")
    labels = clusterer.fit_predict(np.array(embeddings))

    clusters = defaultdict(list)
    for tag, label in zip(unique_tags, labels):
        clusters[int(label)].append(tag)

    id_to_text = {r["id"]: r["text"] for r in tagged}

    client = anthropic.Anthropic()
    themes = []
    noise_tags = clusters.pop(-1, [])

    for cluster_id, member_tags in clusters.items():
        tags_with_freq = sorted(((t, tag_freq[t]) for t in member_tags), key=lambda x: -x[1])
        item_ids = sorted(set(iid for t in member_tags for iid in tag_to_items[t]))
        example_texts = [id_to_text[iid] for iid in item_ids[:6] if iid in id_to_text]

        label = _label_cluster(client, tags_with_freq, example_texts)
        if not label:
            continue

        rq_idx = label.get("research_question_index")
        if not isinstance(rq_idx, int) or not (0 <= rq_idx < len(config.RESEARCH_QUESTIONS)):
            print(f"Cluster {cluster_id}: labeling call returned out-of-range research_question_index {rq_idx!r}, skipping theme")
            continue

        themes.append(
            {
                "theme_id": f"theme_{cluster_id}",
                "theme_name": label["theme_name"],
                "description": label["description"],
                "research_question_index": rq_idx,
                "research_question": config.RESEARCH_QUESTIONS[rq_idx],
                "member_tags": [t for t, _ in tags_with_freq],
                "item_ids": item_ids,
                "item_count": len(item_ids),
                "source_distribution": dict(Counter(r["source"] for r in tagged if r["id"] in item_ids)),
            }
        )
        print(f"Cluster {cluster_id}: {label['theme_name']} ({len(item_ids)} items)")

    themes.sort(key=lambda t: -t["item_count"])

    out_path = path_for(base, "themes", source, sample=from_sample)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(
            {
                "themes": themes,
                "unclustered_tag_count": len(noise_tags),
                "unclustered_tags": noise_tags,
            },
            f,
            ensure_ascii=False,
            indent=2,
        )
    print(f"Wrote {len(themes)} themes to {out_path} ({len(noise_tags)} tags unclustered)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", choices=config.SOURCES, default=None, help="Scope to a single source instead of the full corpus.")
    parser.add_argument("--from-sample", action="store_true", help="Read/write the --tag-sample-scoped artifacts instead of the canonical ones (set automatically by run_pipeline.py --tag-sample).")
    args = parser.parse_args()
    run(source=args.source, from_sample=args.from_sample)
