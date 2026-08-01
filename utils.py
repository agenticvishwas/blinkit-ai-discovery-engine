import json
import os

import config

_PATH_MAP = {
    "tags": (config.THEMES_DIR, "tags{sample}{suffix}.jsonl"),
    "themes": (config.THEMES_DIR, "themes{sample}{suffix}.json"),
    "insights": (config.INSIGHTS_DIR, "insights{sample}{suffix}.json"),
    "validation": (config.INSIGHTS_DIR, "validation_report{sample}{suffix}.json"),
    "spotcheck": (config.INSIGHTS_DIR, "spotcheck_worksheet{sample}{suffix}.csv"),
}


def path_for(base, kind, source=None, sample=False):
    """Canonical output path for a pipeline artifact, optionally scoped to one
    source and/or to a --tag-sample run.

    Full-corpus runs (source=None) keep the original unsuffixed filenames;
    scoped runs (source='reddit') get a '__reddit' suffix so they never
    clobber the canonical full-corpus outputs. sample=True inserts a
    '_sample' marker (before the source suffix) so a --tag-sample run's
    every downstream artifact (tags/themes/insights/validation/spotcheck)
    lands in its own files too, never touching the canonical or
    source-scoped ones.
    """
    subdir, pattern = _PATH_MAP[kind]
    suffix = f"__{source}" if source else ""
    sample_part = "_sample" if sample else ""
    return os.path.join(base, subdir, pattern.format(sample=sample_part, suffix=suffix))


def write_jsonl(records, path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"Wrote {len(records)} records to {path}")


def read_jsonl(path):
    records = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                records.append(json.loads(line))
    return records
