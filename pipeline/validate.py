"""Stage 5: validate insight quality.

Runs the automated checks (triangulation, rating-correlation sanity check,
self-consistency re-tagging) and generates a worksheet for the one check that
genuinely needs a human: spot-checking tag accuracy. The automated checks are
real computations over the actual pipeline output, not simulated scores.
"""
import sys
import os
import json
import random
import csv
import argparse

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from dotenv import load_dotenv
import anthropic
import config
from utils import read_jsonl, path_for
from tag_extraction import _tag_one  # reuse the exact same tagging call for self-consistency

load_dotenv(os.path.join(os.path.dirname(__file__), "..", ".env"))

COUNTER_EVIDENCE_MODEL = "claude-haiku-4-5-20251001"

COUNTER_TOOL = {
    "name": "record_counter_evidence",
    "description": "Judge whether any of the provided items contradict a stated insight.",
    "input_schema": {
        "type": "object",
        "properties": {
            "has_counter_evidence": {"type": "boolean"},
            "contradicting_item_ids": {"type": "array", "items": {"type": "string"}},
            "explanation": {"type": "string"},
        },
        "required": ["has_counter_evidence", "contradicting_item_ids", "explanation"],
    },
}

FRAMING_TOOL = {
    "name": "record_framing",
    "description": "Judge whether an insight statement's core claim is itself a frustration, failure, problem, or barrier for users.",
    "input_schema": {
        "type": "object",
        "properties": {
            "frames_negative": {
                "type": "boolean",
                "description": (
                    "True only if the insight's central claim IS a frustration/failure/problem/barrier "
                    "experienced by users. False for positive or neutral findings that merely mention a "
                    "related word in passing (e.g. 'users avoid leaving home' is a convenience finding, "
                    "not a frustration one)."
                ),
            },
        },
        "required": ["frames_negative"],
    },
}


def _judge_negative_framing(client, statement):
    """Cheap Haiku judgment call: does this insight's core claim frame a user
    frustration/failure/problem? Replaces a prior naive keyword-substring
    match (e.g. 'avoid', 'complain') that produced false positives on
    statements which merely contained one of those words without actually
    being frustration-framed.
    """
    resp = client.messages.create(
        model=COUNTER_EVIDENCE_MODEL,
        max_tokens=200,
        tools=[FRAMING_TOOL],
        tool_choice={"type": "tool", "name": "record_framing"},
        messages=[
            {
                "role": "user",
                "content": (
                    f"Insight statement: {statement}\n\n"
                    "Does this insight's core claim frame a frustration, failure, problem, or barrier for users?"
                ),
            }
        ],
    )
    for block in resp.content:
        if block.type == "tool_use":
            return bool(block.input.get("frames_negative"))
    return False


def triangulation_check(report):
    total, triangulated = 0, 0
    for q in report:
        for insight in q["insights"]:
            total += 1
            if insight.get("source_diversity", 0) >= 2:
                triangulated += 1
    rate = triangulated / total if total else None
    return {"total_insights": total, "triangulated": triangulated, "triangulation_rate": rate}


def rating_correlation_check(client, report, tagged):
    rated = [r for r in tagged if r.get("rating") is not None]
    global_avg = sum(r["rating"] for r in rated) / len(rated) if rated else None

    results = []
    for q in report:
        for insight in q["insights"]:
            quote_ratings = [qt["rating"] for qt in insight.get("example_quotes", []) if qt.get("rating") is not None]
            if not quote_ratings or global_avg is None:
                continue
            insight_avg = sum(quote_ratings) / len(quote_ratings)
            skews_negative = _judge_negative_framing(client, insight["statement"])
            consistent = (insight_avg < global_avg) if skews_negative else True
            results.append(
                {
                    "statement": insight["statement"][:100],
                    "insight_avg_rating": round(insight_avg, 2),
                    "global_avg_rating": round(global_avg, 2),
                    "flagged_as_negative_themed": skews_negative,
                    "consistent_with_ratings": consistent,
                }
            )
    pass_rate = sum(r["consistent_with_ratings"] for r in results) / len(results) if results else None
    return {"global_avg_rating": global_avg, "checks": results, "pass_rate": pass_rate}


def self_consistency_check(client, tagged, sample_size=20):
    sample = random.sample(tagged, min(sample_size, len(tagged)))
    agreements = []
    for record in sample:
        retag = _tag_one(client, record)
        if not retag:
            continue
        original_tags = set(record.get("tags", []))
        new_tags = set(retag.get("tags", []))
        if not original_tags and not new_tags:
            continue
        jaccard = len(original_tags & new_tags) / len(original_tags | new_tags) if (original_tags | new_tags) else 0
        agreements.append(jaccard)
    avg_agreement = sum(agreements) / len(agreements) if agreements else None
    return {"sample_size": len(agreements), "avg_jaccard_agreement": avg_agreement}


def counter_evidence_check(client, report, tagged, per_insight_candidates=15):
    id_to_record = {r["id"]: r for r in tagged}
    results = []
    for q in report:
        for insight in q["insights"]:
            candidate_ids = random.sample(list(id_to_record), min(per_insight_candidates, len(id_to_record)))
            candidates_block = "\n".join(f"[{cid}] {id_to_record[cid]['text'][:200]}" for cid in candidate_ids)
            try:
                resp = client.messages.create(
                    model=COUNTER_EVIDENCE_MODEL,
                    max_tokens=400,
                    tools=[COUNTER_TOOL],
                    tool_choice={"type": "tool", "name": "record_counter_evidence"},
                    messages=[
                        {
                            "role": "user",
                            "content": f"Insight: {insight['statement']}\n\nCandidate items:\n{candidates_block}\n\nDo any of these contradict the insight?",
                        }
                    ],
                )
                for block in resp.content:
                    if block.type == "tool_use":
                        results.append({"statement": insight["statement"][:100], **block.input})
            except anthropic.APIError as e:
                print(f"Counter-evidence check failed for one insight: {e}")
    return results


def write_spotcheck_worksheet(tagged, path, n=40):
    sample = random.sample(tagged, min(n, len(tagged)))
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(["id", "source", "text", "ai_tags", "ai_sentiment", "agree_with_tags(y/n)", "notes"])
        for r in sample:
            writer.writerow([r["id"], r["source"], r["text"][:500], "; ".join(r.get("tags", [])), r.get("sentiment", ""), "", ""])
    print(f"Wrote spot-check worksheet ({len(sample)} items) to {path} — fill in the agree/notes columns by hand.")


def run(source=None, from_sample=False):
    base = os.path.join(os.path.dirname(__file__), "..")
    tagged = read_jsonl(path_for(base, "tags", source, sample=from_sample))
    with open(path_for(base, "insights", source, sample=from_sample), encoding="utf-8") as f:
        report = json.load(f)

    client = anthropic.Anthropic()

    triangulation = triangulation_check(report)
    rating_check = rating_correlation_check(client, report, tagged)
    consistency = self_consistency_check(client, tagged)
    counter_evidence = counter_evidence_check(client, report, tagged)

    write_spotcheck_worksheet(tagged, path_for(base, "spotcheck", source, sample=from_sample))

    validation_report = {
        "triangulation": triangulation,
        "rating_correlation": rating_check,
        "self_consistency": consistency,
        "counter_evidence": counter_evidence,
        "human_spot_check": "See spotcheck_worksheet.csv — fill in manually, then compute agreement rate.",
    }

    out_path = path_for(base, "validation", source, sample=from_sample)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(validation_report, f, ensure_ascii=False, indent=2)

    print(json.dumps({k: v for k, v in validation_report.items() if k != "counter_evidence"}, indent=2, default=str))
    print(f"Full validation report written to {out_path}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", choices=config.SOURCES, default=None, help="Scope to a single source instead of the full corpus.")
    parser.add_argument("--from-sample", action="store_true", help="Read/write the --tag-sample-scoped artifacts instead of the canonical ones (set automatically by run_pipeline.py --tag-sample).")
    args = parser.parse_args()
    run(source=args.source, from_sample=args.from_sample)
