"""Orchestrates the full discovery engine pipeline end to end.

Each stage is a standalone script (so it can also be run/inspected on its
own); this just calls them in order with the current interpreter, stopping on
the first failure. Intermediate output lives under data/ so a run can be
resumed by re-running from a later --from-stage.
"""
import argparse
import subprocess
import sys
import os

sys.path.insert(0, os.path.dirname(__file__))
import config

BASE = os.path.dirname(__file__)

SOURCE_SCOPED_STAGES = {"tag_extraction", "theme_clustering", "insight_synthesis", "validate"}

STAGES = [
    ("scrape_play_store", ["scrapers/play_store.py"]),
    ("scrape_app_store", ["scrapers/app_store.py"]),
    ("scrape_reddit", ["scrapers/reddit.py"]),
    ("scrape_product_reviews", ["scrapers/product_reviews.py"]),
    ("normalize", ["pipeline/normalize.py"]),
    ("tag_extraction", ["pipeline/tag_extraction.py"]),
    ("theme_clustering", ["pipeline/theme_clustering.py"]),
    ("insight_synthesis", ["pipeline/insight_synthesis.py"]),
    ("validate", ["pipeline/validate.py"]),
]


def run():
    parser = argparse.ArgumentParser()
    parser.add_argument("--from-stage", default=None, help="Stage name to start from (skips earlier stages).")
    parser.add_argument("--skip-scrape", action="store_true", help="Skip all scraper stages, reuse existing data/raw/*.jsonl.")
    parser.add_argument("--tag-sample", type=int, default=None, help="Pass --sample N to tag_extraction (cheap sanity-check run).")
    parser.add_argument("--source", choices=config.SOURCES, default=None, help="Scope the whole run to one source: only that source's scraper runs, and tag/theme/insight/validate stages write __source-suffixed outputs instead of the canonical full-corpus ones.")
    args = parser.parse_args()

    started = args.from_stage is None
    for name, cmd in STAGES:
        if not started:
            if name == args.from_stage:
                started = True
            else:
                continue

        if args.skip_scrape and name.startswith("scrape_"):
            print(f"Skipping {name} (--skip-scrape)")
            continue

        if args.source and name.startswith("scrape_") and name != f"scrape_{args.source}":
            print(f"Skipping {name} (--source {args.source})")
            continue

        full_cmd = [sys.executable] + cmd
        if name == "tag_extraction" and args.tag_sample:
            full_cmd += ["--sample", str(args.tag_sample)]
        if name in SOURCE_SCOPED_STAGES and args.source:
            full_cmd += ["--source", args.source]
        # Downstream stages need to read the --tag-sample-scoped tags file (and
        # write their own sample-scoped outputs) rather than the canonical
        # ones — tag_extraction itself doesn't take --from-sample since
        # --sample N already tells it to write the sample-scoped file.
        if name in SOURCE_SCOPED_STAGES and name != "tag_extraction" and args.tag_sample:
            full_cmd += ["--from-sample"]

        print(f"\n=== Running stage: {name} ===")
        result = subprocess.run(full_cmd, cwd=BASE)
        if result.returncode != 0:
            print(f"Stage {name} failed (exit {result.returncode}). Stopping.")
            sys.exit(result.returncode)

    print("\nPipeline complete.")


if __name__ == "__main__":
    run()
