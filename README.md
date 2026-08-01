# Blinkit Discovery Engine

An AI-powered pipeline that gathers real user feedback about Blinkit from
four public sources and turns it into evidence-backed answers to the 8
research questions in [`docs/part1.md`](docs/part1.md) — plus a Streamlit
app (`chat_app.py`) that puts those answers behind an evidence-grounded RAG
chat, a live dashboard, and a one-click way to re-run the pipeline itself.

This is the Part 1 (+ prototype) codebase of a 4-part case study; Parts 2-4
are documented separately under [`docs/`](#case-study-parts-2-4) — validating
these AI-generated insights against real user interviews, defining the root
problem, and proposing an MVP.

## Why these design choices

- **Real data, not synthetic.** All four sources are scraped live, no
  hand-written examples.
- **Cheap model for volume, expensive model for judgment.** Claude Haiku
  tags every individual item (high volume, low cost). Claude Sonnet only
  synthesizes the final ~8 insight statements (low volume, needs judgment).
- **Structured output throughout.** Every Claude call uses tool-use
  (function calling), not free-text parsing — tags, theme labels, and
  insights are all typed JSON.
- **Validation is a first-class pipeline stage**, not an afterthought — see
  below.

## Architecture

```mermaid
flowchart LR
    subgraph Collection["Collection — scrapers/"]
        direction TB
        SP["play_store.py<br/><i>google-play-scraper</i>"]
        SA["app_store.py<br/><i>Apple RSS feed</i>"]
        SR["reddit.py<br/><i>Pullpush API</i>"]
        SM["product_reviews.py<br/><i>requests + BeautifulSoup</i>"]
    end

    RAW[("data/raw/*.jsonl")]

    subgraph Processing["Processing — pipeline/, orchestrated by run_pipeline.py"]
        direction TB
        NORM["normalize.py"]
        TAG["tag_extraction.py"]
        CLUS["theme_clustering.py"]
        SYN["insight_synthesis.py"]
        VAL["validate.py"]
        NORM --> TAG --> CLUS --> SYN --> VAL
    end

    subgraph AI["AI / ML services"]
        direction TB
        HAIKU["Claude Haiku<br/>tagging · cluster labeling · counter-evidence"]
        SONNET["Claude Sonnet<br/>insight synthesis · RAG chat · hypotheses"]
        LOCAL["sentence-transformers + HDBSCAN<br/>local, no API cost"]
    end

    OUT[("data/processed, data/themes,<br/>data/insights")]

    subgraph App["Application — chat_app.py (Streamlit)"]
        direction TB
        UI["💬 Chat · 📊 Dashboard<br/>📋 Report · 🔮 Hypotheses · ⚙️ Run Analysis"]
    end

    SP --> RAW
    SA --> RAW
    SR --> RAW
    SM --> RAW
    RAW --> NORM
    VAL --> OUT

    TAG -. calls .-> HAIKU
    CLUS -. calls .-> LOCAL
    CLUS -. calls .-> HAIKU
    SYN -. calls .-> SONNET
    VAL -. calls .-> HAIKU

    OUT --> UI
    UI -. RAG chat + hypotheses .-> SONNET
    UI -. "⚙️ Run Analysis" triggers .-> Processing
```

`run_pipeline.py` orchestrates every stage in `Processing` in order (and the
four scrapers before it), so the whole system can also be run as one command
— see [Running it](#running-it). `chat_app.py` sits on top of `data/` and can
also trigger `run_pipeline.py` itself as a subprocess from its "Run Analysis"
tab — see [RAG chat (Streamlit)](#rag-chat-streamlit).

## 1. How the workflow gathers and analyzes data

Four sources, each an independent scraper under `scrapers/` (so one source
failing doesn't block the others):

| Source | Method | Notes |
|---|---|---|
| Google Play Store reviews | `google-play-scraper` | No auth needed |
| Apple App Store reviews | Apple's public customer-reviews RSS feed, fetched directly with `requests` | The India storefront feed returns 0 entries for this app (observed, not a bug) — real Blinkit reviews exist under the US/UK/UAE storefronts instead, so those are used |
| Reddit discussions | [Pullpush API](https://pullpush.io) (Pushshift successor), no auth | Rate-limits aggressively; scraper retries with backoff |
| MouthShut product reviews | `requests` + `BeautifulSoup` on individual review permalinks | MouthShut's *listing* page is client-rendered (unscrapable with plain requests); individual `/review/blinkit-review-<slug>` pages are server-rendered. URLs were discovered via search rather than crawled, since the listing page couldn't be walked automatically — an honest, smaller subset (18 reviews) rather than a fabricated large one |

Raw output → `data/raw/*.jsonl`. `pipeline/normalize.py` then merges all four
into one corpus: unifies the schema, strips PII-ish tokens (emails, URLs,
`[deleted]`/`[removed]` markers — no usernames are ever collected in the
first place), drops non-English and low-signal (<20 chars / <4 words) text,
and dedupes. Output → `data/processed/corpus.jsonl`.

## 2. How themes are identified

Two-pass "open coding → axial coding", mirroring qualitative research
method:

1. **Open coding** (`pipeline/tag_extraction.py`, Claude Haiku, one call per
   item): extracts 3-6 specific behavioral tags per review/post (e.g.
   `repeat-buying`, `trust-in-new-category`, `delivery-friction`) plus
   sentiment and a boolean for whether the text discusses trying/avoiding a
   *new* category. Supports `--sample N` for a cheap sanity check before
   spending on the full corpus.
2. **Axial coding** (`pipeline/theme_clustering.py`): the resulting tag
   vocabulary is embedded locally with `sentence-transformers`
   (`all-MiniLM-L6-v2` — free, no extra API) and clustered with HDBSCAN.
   Each cluster is then labeled with one cheap Claude Haiku call (name +
   description + which of the 8 research questions it best answers) — one
   call per *cluster*, not per item, keeping this step cheap regardless of
   corpus size.

Output → `data/themes/themes.json`.

## 3. How insights are generated

`pipeline/insight_synthesis.py`: for each of the 8 research questions,
Claude Sonnet is given only the themes mapped to that question plus their
supporting quotes, and asked (via tool-use) to produce 1-3 specific,
falsifiable insight statements, each with a strength rating (`strong` /
`moderate` / `weak`) and the item IDs it's actually grounded in — explicitly
instructed not to invent facts or overstate thin evidence. One call per
research question (8 total), not per item.

Output → `data/insights/insights.json`.

## 4. How insight quality was validated

`pipeline/validate.py` runs four checks against the real pipeline output
(no simulated scores):

- **Triangulation** — an insight only counts as well-supported if its quotes
  span ≥2 independent sources, not one Reddit thread. Reported as a pass
  rate.
- **Rating-correlation sanity check** — a falsifiable check: insights framed
  around frustration/failure should be backed by quotes with below-average
  star ratings. If a "frustration" insight's quotes actually average *above*
  the corpus rating, that's a red flag the check surfaces. Whether an insight
  counts as "frustration-framed" is itself judged by a cheap Claude Haiku
  tool-use call on the insight's statement (not keyword matching — an earlier
  keyword-substring version produced false positives, e.g. flagging a
  convenience insight because it contained the word "avoid").
- **Self-consistency** — a random sample of already-tagged items is
  re-tagged from scratch with the same Haiku call; Jaccard overlap between
  the two tag sets is reported as a reliability proxy.
- **Counter-evidence pass** — for each insight, a fresh set of random corpus
  items (not the ones used to build the insight) is shown to Claude, asked
  explicitly to find contradictions — a deliberate check against
  confirmation bias.
- **Human spot-check** — the one check that genuinely needs a person:
  `validate.py` generates `data/insights/spotcheck_worksheet.csv` (a random
  sample of tagged items with blank agree/disagree columns) rather than
  fabricating a human-in-the-loop score.

Output → `data/insights/validation_report.json` and
`data/insights/spotcheck_worksheet.csv`.

## Workflow, end to end

The four numbered sections above, as one pipeline — annotated with the real
counts from the actual run (see [Results](#results-from-the-actual-run)):

```mermaid
flowchart TD
    A["4 public sources<br/>Play Store · App Store · Reddit · MouthShut"] --> B["Scrape<br/>scrapers/*.py"]
    B --> C["818 raw items<br/>data/raw/*.jsonl"]
    C --> D["Normalize<br/>dedupe · PII-strip · lang-filter<br/>normalize.py"]
    D --> E["587 clean items<br/>data/processed/corpus.jsonl"]

    E --> F["Open coding<br/>Claude Haiku, 1 call/item<br/>tag_extraction.py"]
    F --> G["1,388 unique tags<br/>data/themes/tags.jsonl"]
    G --> H["Axial coding<br/>local embeddings + HDBSCAN<br/>+ Claude Haiku cluster labeling<br/>theme_clustering.py"]
    H --> I["54 named themes<br/>mapped to the 8 research questions<br/>data/themes/themes.json"]

    I --> J["Synthesis<br/>Claude Sonnet, 1 call/question<br/>insight_synthesis.py"]
    J --> K["24 insight statements<br/>strength-rated, quote-grounded<br/>data/insights/insights.json"]

    K --> L{"Validation<br/>validate.py"}
    L --> M["Triangulation<br/>46% multi-source"]
    L --> N["Rating-correlation<br/>100% consistent"]
    L --> O["Self-consistency<br/>0.40 Jaccard"]
    L --> P["Counter-evidence<br/>20/24 flagged"]
    L --> Q["Human spot-check<br/>worksheet generated"]
    M --> R["data/insights/validation_report.json"]
    N --> R
    O --> R
    P --> R
    Q --> S["data/insights/spotcheck_worksheet.csv"]
```

## Results from the actual run

Real numbers from the pipeline run in `data/`, not illustrative estimates:

| Stage | Result |
|---|---|
| Raw scraped | 818 items (200 Play Store, 200 App Store, 400 Reddit, 18 MouthShut) |
| After cleaning/dedup | 587 items (`normalize.py` dropped 172 low-signal, 33 non-English, 26 duplicates) |
| Tags extracted | 587/587 items, 1,388 unique tags |
| Themes found | 54 named themes (982 tags fell into no cluster — HDBSCAN correctly leaves genuinely one-off tags unclustered rather than forcing them into a theme) |
| Insights synthesized | 24 (1-3 per research question, all 8 questions covered) |

Validation results:

| Check | Result | Reading |
|---|---|---|
| Triangulation | 11/24 insights (46%) backed by ≥2 independent sources | Realistic for a lean corpus — flags which insights are single-source and should be treated as directional, not confirmed |
| Rating-correlation sanity check | 15/15 checks consistent (100%) | Frustration-framed insights are backed by below-average-rating quotes, as they should be. (An earlier version of this check used keyword-substring matching to decide "frustration-framed" and produced 2 false-positive flags; it now uses a Haiku semantic judgment call instead — see [How insight quality was validated](#4-how-insight-quality-was-validated).) |
| Self-consistency (re-tagging) | avg Jaccard overlap 0.40 across 20 re-tagged items | Real, and worth being honest about both ways: Haiku's tag *wording* varies run-to-run (synonyms, different framing) even when the underlying judgment is similar, **and** this metric itself is noisy — a re-run with a fresh random 20-item sample moved it from 0.15 to 0.40. Read it as "meaningfully below 1.0, i.e. tag wording isn't perfectly reproducible" rather than as a precise number |
| Counter-evidence pass | 20/24 insights had at least one contradicting quote surfaced from a random resample | Expected for population-level behavioral claims — no insight claims universality, and the pass demonstrates the pipeline actively looks for disconfirmation rather than only confirming itself |
| Human spot-check | Worksheet generated (40 items), not yet completed | The one check intentionally left for a person — see `data/insights/spotcheck_worksheet.csv` |

The self-consistency number in particular is a real, useful finding: it argues for reading individual tags as *directional signal feeding into themes* (which is how they're used downstream) rather than as precise, reproducible labels in isolation.

## Running it

```bash
python -m venv .venv && .venv/Scripts/activate  # or source .venv/bin/activate on Mac/Linux
pip install -r requirements.txt
echo ANTHROPIC_API_KEY=sk-ant-... > .env      # create .env with your key
python run_pipeline.py                       # full run
python run_pipeline.py --tag-sample 20       # cheap sanity-check run first
python run_pipeline.py --skip-scrape         # reuse existing data/raw/*.jsonl
python run_pipeline.py --from-stage tag_extraction  # resume a partial run
```

## On-demand analysis by source

`--source` scopes the whole pipeline to one data source instead of the merged
corpus — the scraper for that source runs (or reuse existing raw data with
`--skip-scrape`), and every downstream stage writes `__{source}`-suffixed
outputs instead of touching the canonical full-corpus files:

```bash
python run_pipeline.py --source reddit                  # fresh Reddit scrape + scoped analysis
python run_pipeline.py --source reddit --skip-scrape     # reuse data/raw/reddit.jsonl
```

Produces `data/themes/tags__reddit.jsonl`, `themes__reddit.json`,
`data/insights/insights__reddit.json`, `validation_report__reddit.json` —
`tags.jsonl` / `themes.json` / `insights.json` / `validation_report.json`
(the full-corpus files) are never touched by a scoped run.

**Trade-off, observed in practice**: running `--source reddit` against the
real data produced only 2 themes (vs. 54 for the full corpus) and mapped
insights for just 2 of the 8 research questions, with a 0% triangulation
rate — expected, since triangulation specifically requires ≥2 independent
sources and there's only one here. Scoped runs are useful for refreshing or
drilling into one source quickly, not as a replacement for the full-corpus
run when you need well-triangulated insights.

## RAG chat (Streamlit)

`chat_app.py` is a Streamlit chat interface over the corpus — answers the 8
research questions (and reasonable follow-ups) grounded in real retrieved
quotes plus the already-synthesized insights, not the model's general
knowledge about Blinkit.

```bash
streamlit run chat_app.py
```

**Request-time workflow** — distinct from the offline pipeline above: this
runs synchronously per chat turn, not as a batch job.

```mermaid
sequenceDiagram
    participant U as User
    participant App as chat_app.py
    participant Emb as sentence-transformers<br/>(local, cached index)
    participant Claude as Claude Sonnet

    U->>App: Ask a question (or click a suggested research question)
    App->>Emb: encode(question)
    Emb-->>App: query embedding
    App->>App: cosine-similarity top-10<br/>over the scope's pre-built corpus index
    App->>Claude: system prompt (insights summary)<br/>+ history + question + top-10 quotes
    Claude-->>App: streamed answer with inline [quote_id] citations
    App-->>U: streamed answer + "Evidence" expander (the exact quotes used)
```

The same `retrieve()` step also grounds the 🔮 Hypotheses tab, except there
Claude is asked (via forced tool-use, not streaming) to extrapolate *beyond*
the retrieved evidence rather than answer strictly from it — see the
Hypotheses tab description below.

- **Retrieval**: corpus embedded locally with the same `sentence-transformers`
  model used for clustering (no extra API cost), cosine-similarity top-10 per
  question, cached in memory per session.
- **Grounding**: every answer is generated only from the retrieved quotes +
  a summary of the current scope's synthesized insights; the system prompt
  requires inline quote-id citations (e.g. `[reddit_1k3rdrl]`) and an explicit
  "insufficient evidence" admission rather than a guess — verified directly:
  when a follow-up question ("which barrier is easiest to fix first?") pulled
  mostly off-topic quotes, the model called that out explicitly instead of
  answering confidently anyway.
- **Scope selector**: sidebar dropdown always lists "All sources" plus all 4
  canonical sources, regardless of whether each has been analyzed yet — a
  source that hasn't been run via `--source` shows an honest empty state in
  Dashboard/Report rather than being hidden from the selector, and Chat
  falls back to that source's slice of the cleaned corpus (not the full
  merged corpus) so retrieval stays correctly scoped even before tagging.
- Retrieval and generation are implemented as plain functions (`retrieve`,
  `ask`) with no Streamlit dependency, importable and testable without
  running the server — only the UI wiring at the bottom of `chat_app.py`
  needs `streamlit run`.

The app has five tabs, all scoped to the same sidebar selector:

- **💬 Chat** — opens with the 8 research questions from `docs/part1.md` as
  one-click buttons (prepopulate the chat input, don't auto-answer without
  being clicked); freeform follow-ups work too.
- **📊 Dashboard** — live stats computed from whatever's actually on disk for
  the current scope (not hardcoded): raw counts by source, corpus size after
  cleaning, tag/theme/insight counts, the same validation metrics from
  `validation_report.json` as `st.metric` cards, and an expandable "how this
  was processed" explainer of all 6 pipeline stages for a non-technical
  reader.
- **📋 Themes & Insights Report** — every theme (name, description, size,
  source mix, mapped question) and every synthesized insight (strength
  badge, statement, evidence quotes), browsable without touching the
  underlying JSON files.
- **🔮 Hypotheses** — deliberately a different mode from Insights: one Sonnet
  call (`generate_hypotheses()`) extrapolates 5-8 testable hypotheses
  *beyond* what the evidence directly proves — plausible explanations,
  segment predictions, or intervention ideas — each labeled with an honest
  `grounded` / `moderate` / `speculative` level, the specific reasoning leap
  made, and a concrete way to test it (e.g. "3-arm A/B test: current fee
  display vs. itemized fees vs. equivalent discount"). The tab opens with an
  explicit warning distinguishing this from the strictly evidence-grounded
  Insights tab, so extrapolation is never mistaken for validated fact.
  Cached per scope in session state so switching tabs doesn't lose it or
  trigger a repeat API call. (Found in testing: the first version's
  `max_tokens=2000` silently truncated the tool call mid-generation —
  `stop_reason: max_tokens` with an empty `{}` result — for 5-8 detailed
  hypotheses; raised to 4096 and added the same stringified-array recovery
  used in `insight_synthesis.py` as a safety net.)
- **⚙️ Run Analysis** — triggers the real pipeline from the browser: "All
  sources" or a single source, with checkboxes for skip-scrape, which stage
  to start from, and an optional cheap tag-sample. Runs `run_pipeline.py` as
  a subprocess (`build_pipeline_command()` — the exact CLI invocation, so the
  UI never duplicates orchestration logic) and streams its real stdout live
  into an `st.status` log box, so nothing about "how it's processed" is
  hidden behind a spinner. A confirmation checkbox gates the Run button,
  since this makes real Claude API calls (and live scrapes, unless skipped).
  After a run, it clears the cached embedding index and shows the same
  metric cards as the Dashboard for whatever scope was just run.
  Verified directly: the subprocess-streaming mechanism was tested with a
  real `--source reddit --skip-scrape --from-stage validate` run — first
  output line arrived in 0.2s (not buffered until the end) and the process
  completed cleanly.

To make this a public URL rather than a local one: connect this repo at
[share.streamlit.io](https://share.streamlit.io) (Streamlit Community
Cloud) — not done yet, but the repo is already on GitHub
([agenticvishwas/blinkit-ai-discovery-engine](https://github.com/agenticvishwas/blinkit-ai-discovery-engine)),
so nothing else blocks it.

## Case study parts 2-4

This README and codebase cover Part 1 (the discovery engine) plus the
`chat_app.py` prototype. The rest of the case study is written up as docs,
not code:

| Part | Doc | What it does |
|---|---|---|
| 1 | [`docs/part1.md`](docs/part1.md) | The 8 research questions this whole engine answers |
| 2 | [`docs/part2.md`](docs/part2.md) | 6 primary interviews (Trust-Ready young-professional segment) validating the AI-generated insights against real people |
| 3 | [`docs/part3-problem-definition.md`](docs/part3-problem-definition.md) | Reconciles Part 1's insights against the Part 2 interviews insight-by-insight (confirmed / challenged / sharpened), then defines the root problem and target segment |
| 4 | [`docs/part4-mvp-proposal.md`](docs/part4-mvp-proposal.md) | Three MVP options scored in a decision matrix; recommends an **Occasion Concierge Agent** — a conversational agent that extends `chat_app.py`'s retrieval stack to curate occasion-based collections with trust-grounded rationale. Proposed and scoped, **not yet built** — no `concierge_app.py` exists in this repo yet |

Supporting docs: [`docs/problemStatement.md`](docs/problemStatement.md) (the
original assignment brief) and [`docs/user-research.md`](docs/user-research.md)
(raw interview transcripts backing Part 2/3).

## Known limitations (lean-scope, by design)

- ~600-item corpus after cleaning, not a full-scale crawl — depth of method
  over volume, per project scope.
- MouthShut coverage (18 reviews) is smaller than the other three sources,
  because its review listing page isn't scrapable without a headless
  browser, which was intentionally out of scope.
- Pullpush is a community-run, best-effort Reddit mirror, not the official
  Reddit API — acceptable for this scope, but not guaranteed uptime.
