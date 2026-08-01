"""Stage 4: insight generation — for each research question, synthesize an
evidence-backed insight from its mapped themes using Claude Sonnet (higher
quality than the Haiku tagging pass; this is the expensive, low-volume step —
one call per research question, not per item).
"""
import sys
import os
import json
import argparse

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from dotenv import load_dotenv
import anthropic
import config
from utils import read_jsonl, path_for

load_dotenv(os.path.join(os.path.dirname(__file__), "..", ".env"))

MODEL = "claude-sonnet-5"

INSIGHT_TOOL = {
    "name": "record_insights",
    "description": "Record evidence-backed insight statements for a research question, derived only from the given themes and quotes.",
    "input_schema": {
        "type": "object",
        "properties": {
            "insights": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "statement": {"type": "string", "description": "A specific, falsifiable insight statement (not a vague generality)."},
                        "strength": {"type": "string", "enum": ["strong", "moderate", "weak"]},
                        "reasoning": {"type": "string", "description": "Why this strength rating, referencing evidence volume/diversity."},
                        "supporting_quote_ids": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "item ids (from the provided evidence) that best support this insight.",
                        },
                    },
                    "required": ["statement", "strength", "reasoning", "supporting_quote_ids"],
                },
            }
        },
        "required": ["insights"],
    },
}

SYSTEM_PROMPT = (
    "You are a product research analyst synthesizing insights for Blinkit's Growth "
    "team about category-expansion behavior. You will be given one research question "
    "and the themes + example quotes discovered for it from real user feedback. "
    "Produce 1-3 specific, evidence-grounded insight statements. Only claim what the "
    "evidence supports — if evidence is thin, say so via a 'weak' strength rating "
    "rather than overstating confidence. Do not invent quotes or facts."
)


def _synthesize(client, question, themes_for_q, id_to_record):
    themes_block = []
    evidence_lookup = {}
    for theme in themes_for_q:
        quote_lines = []
        for iid in theme["item_ids"][:8]:
            record = id_to_record.get(iid)
            if not record:
                continue
            evidence_lookup[iid] = record
            quote_lines.append(f"  [{iid}] ({record['source']}, rating={record.get('rating')}): {record['text'][:250]}")
        themes_block.append(
            f"Theme: {theme['theme_name']} — {theme['description']}\n"
            f"Item count: {theme['item_count']}, sources: {theme['source_distribution']}\n"
            + "\n".join(quote_lines)
        )

    resp = client.messages.create(
        model=MODEL,
        max_tokens=1500,
        system=SYSTEM_PROMPT,
        tools=[INSIGHT_TOOL],
        tool_choice={"type": "tool", "name": "record_insights"},
        messages=[
            {
                "role": "user",
                "content": f"Research question: {question}\n\n" + "\n\n".join(themes_block),
            }
        ],
    )
    for block in resp.content:
        if block.type == "tool_use":
            insights = block.input["insights"]
            if isinstance(insights, str):
                # Model occasionally emits this field as a string wrapping a stray
                # '<parameter name="insights">[...]</parameter>' artifact around the
                # real JSON array instead of returning a native array. Extract the
                # array body between the first '[' and last ']' and recover it.
                start, end = insights.find("["), insights.rfind("]")
                try:
                    insights = json.loads(insights[start : end + 1]) if start != -1 and end != -1 else []
                except json.JSONDecodeError:
                    print("Could not parse stringified insights, skipping this question's output")
                    insights = []
            return insights, evidence_lookup
    return [], evidence_lookup


def run(source=None, from_sample=False):
    base = os.path.join(os.path.dirname(__file__), "..")
    with open(path_for(base, "themes", source, sample=from_sample), encoding="utf-8") as f:
        theme_data = json.load(f)
    tagged = read_jsonl(path_for(base, "tags", source, sample=from_sample))
    id_to_record = {r["id"]: r for r in tagged}

    themes_by_question = {}
    for theme in theme_data["themes"]:
        themes_by_question.setdefault(theme["research_question_index"], []).append(theme)

    client = anthropic.Anthropic()
    report = []
    out_path = path_for(base, "insights", source, sample=from_sample)

    for idx, question in enumerate(config.RESEARCH_QUESTIONS):
        themes_for_q = themes_by_question.get(idx, [])
        if not themes_for_q:
            report.append({"research_question": question, "insights": [], "note": "No themes mapped to this question."})
            print(f"Q{idx}: no themes mapped, skipping synthesis")
            continue

        insights, evidence_lookup = _synthesize(client, question, themes_for_q, id_to_record)
        for insight in insights:
            if not isinstance(insight, dict):
                continue
            insight["example_quotes"] = [
                {
                    "id": qid,
                    "text": evidence_lookup[qid]["text"][:300],
                    "source": evidence_lookup[qid]["source"],
                    "url": evidence_lookup[qid].get("url"),
                    "rating": evidence_lookup[qid].get("rating"),
                }
                for qid in insight.get("supporting_quote_ids", [])
                if qid in evidence_lookup
            ]
            insight["source_diversity"] = len(set(q["source"] for q in insight["example_quotes"]))
        insights = [i for i in insights if isinstance(i, dict)]

        report.append({"research_question": question, "insights": insights, "theme_names": [t["theme_name"] for t in themes_for_q]})
        print(f"Q{idx}: {len(insights)} insight(s) synthesized")

        # Save incrementally so a later-question failure doesn't lose earlier work.
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)

    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print(f"Wrote insights to {out_path}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", choices=config.SOURCES, default=None, help="Scope to a single source instead of the full corpus.")
    parser.add_argument("--from-sample", action="store_true", help="Read/write the --tag-sample-scoped artifacts instead of the canonical ones (set automatically by run_pipeline.py --tag-sample).")
    args = parser.parse_args()
    run(source=args.source, from_sample=args.from_sample)
