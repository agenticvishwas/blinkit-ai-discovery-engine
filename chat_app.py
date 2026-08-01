"""RAG chat over the Blinkit discovery-engine corpus.

Run with: streamlit run chat_app.py

Retrieval/generation logic lives in plain functions (available_scopes,
load_records, build_index, retrieve, ask) with no Streamlit dependency, so it
can be imported and exercised directly without a running server — all
Streamlit-specific code (st.* calls) is confined to the `if __name__ ==
"__main__":` block at the bottom, which only executes when this file is the
entrypoint (streamlit run / python chat_app.py), not on `import chat_app`.
"""
import os
import sys
import json
import subprocess

sys.path.insert(0, os.path.dirname(__file__))

import numpy as np
from sentence_transformers import SentenceTransformer
from dotenv import load_dotenv
import anthropic
import config
from utils import read_jsonl, path_for

load_dotenv(os.path.join(os.path.dirname(__file__), ".env"))

EMBED_MODEL = "all-MiniLM-L6-v2"
CHAT_MODEL = "claude-sonnet-5"
TOP_K = 10

BASE = os.path.dirname(__file__)


def available_scopes():
    """{'All sources': None, 'play_store': 'play_store', ...} — always all 4
    canonical sources plus "All sources", regardless of whether each one has
    actually been analyzed yet (the UI shows an empty state for those that
    haven't, rather than hiding them from the selector).
    """
    scopes = {"All sources": None}
    for source in config.SOURCES:
        scopes[source] = source
    return scopes


def load_records(scope=None):
    path = path_for(BASE, "tags", scope)
    if os.path.exists(path):
        return read_jsonl(path)
    # Not tagged yet for this scope: fall back to the cleaned corpus, filtered
    # to this source so an unrun scope is still correctly scoped (not silently
    # the full merged corpus).
    corpus = read_jsonl(os.path.join(BASE, config.PROCESSED_DIR, "corpus.jsonl"))
    if scope:
        corpus = [r for r in corpus if r["source"] == scope]
    return corpus


def load_insights_summary(scope=None):
    path = path_for(BASE, "insights", scope)
    if not os.path.exists(path):
        return "(No synthesized insights available for this scope yet.)"
    with open(path, encoding="utf-8") as f:
        report = json.load(f)
    lines = []
    for q in report:
        lines.append(f"Q: {q['research_question']}")
        for insight in q.get("insights", []):
            lines.append(f"  - [{insight['strength']}] {insight['statement']}")
    return "\n".join(lines) if lines else "(No synthesized insights available for this scope yet.)"


def count_jsonl(path):
    if not os.path.exists(path):
        return 0
    with open(path, encoding="utf-8") as f:
        return sum(1 for line in f if line.strip())


def load_themes(scope=None):
    path = path_for(BASE, "themes", scope)
    if not os.path.exists(path):
        return {"themes": [], "unclustered_tag_count": 0}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def load_insights_report(scope=None):
    path = path_for(BASE, "insights", scope)
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def load_validation_report(scope=None):
    path = path_for(BASE, "validation", scope)
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def compute_pipeline_stats(scope=None):
    """Live counts pulled from data/ — mirrors the pipeline stages 1:1 so the
    dashboard always reflects what's actually on disk, not a stale snapshot.
    """
    raw_counts = {s: count_jsonl(os.path.join(BASE, config.RAW_DIR, f"{s}.jsonl")) for s in config.SOURCES}
    corpus_count = count_jsonl(os.path.join(BASE, config.PROCESSED_DIR, "corpus.jsonl"))

    tagged = load_records(scope) if os.path.exists(path_for(BASE, "tags", scope)) else []
    unique_tags = len({t for r in tagged for t in r.get("tags", [])})

    theme_data = load_themes(scope)
    themes = theme_data.get("themes", [])

    insights_report = load_insights_report(scope)
    insight_count = sum(len(q.get("insights", [])) for q in insights_report)
    questions_covered = sum(1 for q in insights_report if q.get("insights"))

    return {
        "raw_counts": raw_counts,
        "raw_total": sum(raw_counts.values()),
        "corpus_count": corpus_count,
        "tagged_count": len(tagged),
        "unique_tags": unique_tags,
        "theme_count": len(themes),
        "unclustered_tags": theme_data.get("unclustered_tag_count", 0),
        "insight_count": insight_count,
        "questions_covered": questions_covered,
    }


def build_index(records, embedder):
    if not records:
        return np.zeros((0, embedder.get_sentence_embedding_dimension()))
    texts = [r["text"] for r in records]
    return np.array(embedder.encode(texts, normalize_embeddings=True, show_progress_bar=False))


def retrieve(query, records, embeddings, embedder, k=TOP_K):
    if not records:
        return []
    q_emb = embedder.encode([query], normalize_embeddings=True)[0]
    scores = embeddings @ q_emb
    top_idx = np.argsort(-scores)[:k]
    return [records[i] for i in top_idx]


def build_system_prompt(insights_summary):
    return (
        "You are a research assistant for Blinkit's Growth team, helping answer questions "
        "about quick-commerce user shopping behavior: repeat-category buying, barriers to "
        "trying new categories, product discovery habits, and unmet needs.\n\n"
        "Background — already-validated insights for the current scope:\n"
        f"{insights_summary}\n\n"
        "For each user question you will also be given freshly retrieved real user quotes. "
        "Answer using ONLY the background insights and the retrieved quotes given to you. "
        "Cite quote ids inline like [reddit_abc123] whenever you draw on a specific quote. "
        "If the evidence given doesn't support an answer, say so explicitly rather than "
        "guessing or using outside knowledge about Blinkit."
    )


def format_evidence_block(quotes):
    return "\n".join(f"[{r['id']}] ({r['source']}, rating={r.get('rating')}): {r['text'][:400]}" for r in quotes)


def ask(client, question, history, records, embeddings, embedder, insights_summary):
    """One RAG turn. `history` is prior {'role','content'} turns (evidence not
    re-injected for old turns, to keep tokens bounded). Returns an unentered
    streaming context manager plus the quotes retrieved for this turn — the
    caller enters the context manager and consumes `.text_stream`.
    """
    quotes = retrieve(question, records, embeddings, embedder)
    augmented = f"{question}\n\nRetrieved evidence:\n{format_evidence_block(quotes)}"
    api_messages = list(history) + [{"role": "user", "content": augmented}]
    stream_ctx = client.messages.stream(
        model=CHAT_MODEL,
        max_tokens=1024,
        system=build_system_prompt(insights_summary),
        messages=api_messages,
    )
    return stream_ctx, quotes


HYPOTHESIS_TOOL = {
    "name": "record_hypotheses",
    "description": "Record testable hypotheses extrapolated from (but going beyond) validated research insights.",
    "input_schema": {
        "type": "object",
        "properties": {
            "hypotheses": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "hypothesis": {
                            "type": "string",
                            "description": "A specific, testable hypothesis about user behavior, a user segment, or a potential intervention — not a restatement of an existing insight.",
                        },
                        "rationale": {
                            "type": "string",
                            "description": "Which insights/themes this extrapolates from, and honestly, the reasoning leap made beyond what the evidence directly shows.",
                        },
                        "how_to_test": {
                            "type": "string",
                            "description": "A concrete way the Growth team could validate or falsify this (e.g. an A/B test, a cohort analysis, a targeted survey) — not vague advice.",
                        },
                        "speculation_level": {
                            "type": "string",
                            "enum": ["grounded", "moderate", "speculative"],
                            "description": "'grounded' = a small, defensible step beyond the evidence; 'moderate' = a real inferential leap; 'speculative' = plausible but thinly supported.",
                        },
                    },
                    "required": ["hypothesis", "rationale", "how_to_test", "speculation_level"],
                },
            }
        },
        "required": ["hypotheses"],
    },
}

HYPOTHESIS_SYSTEM_PROMPT = (
    "You are a growth strategist for Blinkit extrapolating testable hypotheses from "
    "validated research insights about category-expansion behavior (docs/part1.md's 8 "
    "research questions). Unlike insight synthesis — which stays strictly within the "
    "evidence — your job here is to reason one step beyond the data: propose plausible "
    "explanations, segment predictions, or intervention ideas the evidence suggests but "
    "doesn't prove. For every hypothesis, be explicit in the rationale about the reasoning "
    "leap you made, give it an honest speculation_level, and always include a concrete way "
    "to test it. Never present speculation as settled fact."
)


def generate_hypotheses(client, insights_summary, themes):
    """One Sonnet call: validated insights + themes -> extrapolated, testable hypotheses.
    Explicitly a different mode from `ask()` — grounded retrieval answers a question;
    this is deliberately asked to go beyond the evidence, with that leap made visible.
    Returns None (not []) on an API failure, so the caller can tell "the call
    errored" apart from "the call succeeded with zero hypotheses".
    """
    themes_block = "\n".join(f"- {t['theme_name']}: {t['description']} ({t['item_count']} items)" for t in themes[:20])
    try:
        resp = client.messages.create(
            model=CHAT_MODEL,
            max_tokens=4096,
            system=HYPOTHESIS_SYSTEM_PROMPT,
            tools=[HYPOTHESIS_TOOL],
            tool_choice={"type": "tool", "name": "record_hypotheses"},
            messages=[
                {
                    "role": "user",
                    "content": (
                        f"Validated insights for this scope:\n{insights_summary}\n\n"
                        f"Themes for this scope:\n{themes_block}\n\n"
                        "Extrapolate 5-8 testable hypotheses for the Growth team."
                    ),
                }
            ],
        )
    except anthropic.APIError as e:
        print(f"Hypothesis generation failed: {e}")
        return None
    for block in resp.content:
        if block.type == "tool_use":
            hypotheses = block.input.get("hypotheses", [])
            if isinstance(hypotheses, str):
                # Same stringified-array quirk seen in insight_synthesis.py: recover
                # the JSON body between the first '[' and last ']' instead of dropping it.
                start, end = hypotheses.find("["), hypotheses.rfind("]")
                try:
                    hypotheses = json.loads(hypotheses[start : end + 1]) if start != -1 and end != -1 else []
                except json.JSONDecodeError:
                    hypotheses = []
            return [h for h in hypotheses if isinstance(h, dict)]
    return []


STRENGTH_BADGE = {"strong": "🟢 STRONG", "moderate": "🟡 MODERATE", "weak": "🔴 WEAK"}
SPECULATION_BADGE = {"grounded": "🟢 GROUNDED", "moderate": "🟡 MODERATE LEAP", "speculative": "🔴 SPECULATIVE"}
RUN_STAGE_OPTIONS = ["normalize", "tag_extraction", "theme_clustering", "insight_synthesis", "validate"]


def build_pipeline_command(source=None, skip_scrape=True, from_stage=None, tag_sample=None):
    """Build the exact `run_pipeline.py` CLI invocation for a UI-triggered run —
    same entrypoint as the command line, so the UI never duplicates orchestration
    logic. Returned as an argv list, not a shell string (no shell=True anywhere).
    """
    cmd = [sys.executable, os.path.join(BASE, "run_pipeline.py")]
    if source:
        cmd += ["--source", source]
    if skip_scrape:
        cmd += ["--skip-scrape"]
    if from_stage:
        cmd += ["--from-stage", from_stage]
    if tag_sample:
        cmd += ["--tag-sample", str(tag_sample)]
    return cmd

PIPELINE_STAGES_MD = """
1. **Gather** — 4 independent scrapers pull real reviews/discussions (Google Play, Apple App Store, Reddit via Pullpush, MouthShut) → raw JSONL, no synthetic data.
2. **Normalize** — merge sources, dedupe, strip PII-ish tokens (emails/URLs/usernames), drop non-English and low-signal text → one clean corpus.
3. **Open coding** — Claude Haiku tags every item with specific behavioral signals (one call per item), not just sentiment.
4. **Axial coding** — the tag vocabulary is embedded locally (`sentence-transformers`, no extra API cost) and clustered with HDBSCAN; Claude Haiku names each cluster and maps it to one of the 8 research questions.
5. **Synthesis** — Claude Sonnet turns each question's themes + real quotes into specific, strength-rated insight statements — grounded only in the evidence given, not general knowledge.
6. **Validation** — triangulation (≥2 independent sources), a rating-correlation sanity check, self-consistency re-tagging, a counter-evidence pass, and a human spot-check worksheet.

This chat uses the same retrieval + grounding discipline as step 5: every
answer is generated only from retrieved real quotes and the insights above,
with inline citations — not the model's general knowledge about Blinkit.
"""


def _evidence_expander(label, quotes):
    import streamlit as st

    with st.expander(label):
        for s in quotes:
            st.markdown(f"**[{s['id']}]** · {s['source']} · rating={s.get('rating')}\n\n{s['text']}")


if __name__ == "__main__":
    import streamlit as st

    st.set_page_config(page_title="Blinkit Discovery Engine", page_icon="🛒", layout="wide")

    @st.cache_resource(show_spinner="Loading embedding model...")
    def get_embedder():
        return SentenceTransformer(EMBED_MODEL)

    @st.cache_resource(show_spinner="Indexing corpus...")
    def get_index(scope):
        embedder = get_embedder()
        records = load_records(scope)
        return records, build_index(records, embedder)

    @st.cache_resource
    def get_client():
        return anthropic.Anthropic()

    st.title("🛒 Blinkit Discovery Engine")
    st.caption(
        "Real user feedback → themes → validated insights → an evidence-grounded chat. "
        "Answers to Part 1's 8 research questions, not a generic assistant."
    )

    scopes = available_scopes()
    scope_label = st.sidebar.selectbox("Scope", list(scopes.keys()), help="Chat/report/dashboard all scope to this — pick a source that was run via `--source` to drill in.")
    scope = scopes[scope_label]

    records, embeddings = get_index(scope)
    insights_summary = load_insights_summary(scope)
    stats = compute_pipeline_stats(scope)

    st.sidebar.metric("Items in scope", stats["tagged_count"] or len(records))
    st.sidebar.metric("Insights available", stats["insight_count"])
    st.sidebar.metric("Questions covered", f"{stats['questions_covered']}/8")

    if st.sidebar.button("Clear chat", use_container_width=True):
        st.session_state.messages = []

    if "messages" not in st.session_state:
        st.session_state.messages = []
    if "pending_prompt" not in st.session_state:
        st.session_state.pending_prompt = None
    if "last_run" not in st.session_state:
        st.session_state.last_run = None
    if "hypotheses" not in st.session_state:
        st.session_state.hypotheses = None

    tab_chat, tab_dashboard, tab_report, tab_hypo, tab_run = st.tabs(
        ["💬 Chat", "📊 Dashboard", "📋 Themes & Insights Report", "🔮 Hypotheses", "⚙️ Run Analysis"]
    )

    # ---------------------------------------------------------------- Chat --
    with tab_chat:
        if not st.session_state.messages:
            st.caption("Start with one of Part 1's research questions, or type your own below.")
            cols = st.columns(2)
            for i, q in enumerate(config.RESEARCH_QUESTIONS):
                if cols[i % 2].button(q, key=f"suggest_{i}", use_container_width=True):
                    st.session_state.pending_prompt = q
                    st.rerun()

        for msg in st.session_state.messages:
            with st.chat_message(msg["role"]):
                st.markdown(msg["content"])
                if msg.get("sources"):
                    _evidence_expander(f"Evidence ({len(msg['sources'])} quotes)", msg["sources"])

        prompt = st.chat_input("Ask about Blinkit shopping behavior...")
        if not prompt and st.session_state.pending_prompt:
            prompt = st.session_state.pending_prompt
            st.session_state.pending_prompt = None

        if prompt:
            st.session_state.messages.append({"role": "user", "content": prompt})
            with st.chat_message("user"):
                st.markdown(prompt)

            history = [{"role": m["role"], "content": m["content"]} for m in st.session_state.messages[:-1]]

            answer, quotes = None, []
            with st.chat_message("assistant"):
                try:
                    stream_ctx, quotes = ask(get_client(), prompt, history, records, embeddings, get_embedder(), insights_summary)
                    with stream_ctx as stream:
                        answer = st.write_stream(stream.text_stream)
                    if quotes:
                        _evidence_expander(f"Evidence ({len(quotes)} quotes)", quotes)
                except anthropic.APIError as e:
                    st.error(f"The request to Claude failed ({e}). Please try asking again.")

            if answer is not None:
                st.session_state.messages.append({"role": "assistant", "content": answer, "sources": quotes})
                st.rerun()  # redraw so the suggested-question chips don't reappear above a live thread

    # ----------------------------------------------------------- Dashboard --
    with tab_dashboard:
        st.subheader("Corpus")
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Raw scraped", stats["raw_total"])
        c2.metric("After cleaning", stats["corpus_count"])
        c3.metric("Tagged (this scope)", stats["tagged_count"])
        c4.metric("Unique tags", stats["unique_tags"])

        st.caption("Raw items by source")
        st.bar_chart(stats["raw_counts"])

        st.subheader("Themes & insights")
        c5, c6, c7 = st.columns(3)
        c5.metric("Themes identified", stats["theme_count"])
        c6.metric("Insights synthesized", stats["insight_count"])
        c7.metric("Research questions covered", f"{stats['questions_covered']}/8")
        if stats["unclustered_tags"]:
            st.caption(f"{stats['unclustered_tags']} tags didn't cluster into a theme (HDBSCAN leaves genuine one-offs unclustered rather than forcing them in).")

        validation = load_validation_report(scope)
        st.subheader("Validation")
        if not validation:
            st.info("No validation report for this scope yet — run the pipeline's validate stage.")
        else:
            v1, v2, v3, v4 = st.columns(4)
            tri = validation["triangulation"]
            v1.metric("Triangulated", f"{tri['triangulated']}/{tri['total_insights']}", help="Insights backed by ≥2 independent sources.")
            rating = validation["rating_correlation"]
            v2.metric("Rating-consistency", f"{rating['pass_rate']*100:.0f}%" if rating["pass_rate"] is not None else "n/a", help="Frustration-framed insights backed by below-average-rating quotes, as expected.")
            cons = validation["self_consistency"]
            v3.metric("Self-consistency", f"{cons['avg_jaccard_agreement']:.2f}" if cons["avg_jaccard_agreement"] is not None else "n/a", help="Jaccard overlap when re-tagging the same items — a reliability proxy, not a pass/fail score.")
            ce = validation["counter_evidence"]
            ce_rate = sum(1 for c in ce if c.get("has_counter_evidence")) / len(ce) if ce else None
            v4.metric("Counter-evidence found", f"{ce_rate*100:.0f}%" if ce_rate is not None else "n/a", help="Share of insights where a fresh random resample surfaced a contradicting quote — expected to be nonzero for population-level claims.")
            st.caption("Human spot-check worksheet: " + validation.get("human_spot_check", "n/a"))

        st.subheader("How this was processed")
        with st.expander("Pipeline stages", expanded=False):
            st.markdown(PIPELINE_STAGES_MD)

    # -------------------------------------------------------------- Report --
    with tab_report:
        st.subheader(f"Themes ({stats['theme_count']})")
        themes = load_themes(scope).get("themes", [])
        if not themes:
            st.info("No themes for this scope yet — run the pipeline's theme_clustering stage.")
        for t in sorted(themes, key=lambda x: -x["item_count"]):
            with st.expander(f"{t['theme_name']}  ·  {t['item_count']} items"):
                st.markdown(t["description"])
                st.caption(f"Maps to: {t['research_question']}")
                st.caption(f"Source mix: {t['source_distribution']}")
                st.code(", ".join(t["member_tags"][:12]), language=None)

        st.subheader("Insights snapshot")
        report = load_insights_report(scope)
        if not report:
            st.info("No insights for this scope yet — run the pipeline's insight_synthesis stage.")
        for q in report:
            st.markdown(f"#### {q['research_question']}")
            if not q.get("insights"):
                st.caption("No insights synthesized for this question in this scope.")
                continue
            for insight in q["insights"]:
                st.markdown(f"{STRENGTH_BADGE.get(insight['strength'], insight['strength'])} — {insight['statement']}")
                quotes = insight.get("example_quotes", [])
                if quotes:
                    _evidence_expander(f"Evidence ({len(quotes)} quotes)", quotes)

    # ------------------------------------------------------- Hypotheses --
    with tab_hypo:
        st.subheader("Extrapolated hypotheses")
        st.warning(
            "Different from the Insights tab, which is strictly evidence-grounded: "
            "these are extrapolated — plausible explanations, segment predictions, or "
            "intervention ideas the data *suggests* but doesn't prove. Each one shows "
            "the reasoning leap made and how to actually test it. Treat these as a "
            "starting point for experiments, not conclusions."
        )

        scope_insights = load_insights_report(scope)
        if not scope_insights or not any(q.get("insights") for q in scope_insights):
            st.info("No insights for this scope yet — run the pipeline first (⚙️ Run Analysis tab).")
        else:
            if st.button("🔮 Generate hypotheses for this scope", type="primary"):
                with st.spinner("Extrapolating from validated insights..."):
                    hyps = generate_hypotheses(get_client(), insights_summary, load_themes(scope).get("themes", []))
                if hyps is None:
                    st.error("Hypothesis generation failed (the request to Claude errored). Please try again.")
                else:
                    st.session_state.hypotheses = {"scope": scope, "items": hyps}

            cached = st.session_state.hypotheses
            if cached and cached["scope"] == scope:
                for h in cached["items"]:
                    badge = SPECULATION_BADGE.get(h["speculation_level"], h["speculation_level"])
                    st.markdown(f"{badge} — **{h['hypothesis']}**")
                    with st.expander("Rationale & how to test"):
                        st.markdown(f"**Why this is plausible:** {h['rationale']}")
                        st.markdown(f"**How to test it:** {h['how_to_test']}")
                    st.divider()
            elif cached and cached["scope"] != scope:
                st.caption("Hypotheses shown were generated for a different scope — click Generate to refresh for this one.")

    # ----------------------------------------------------------- Run tab --
    with tab_run:
        st.subheader("Run the live discovery pipeline")
        st.caption(
            "Triggers the real pipeline — the same `run_pipeline.py` used from the "
            "command line, run here as a subprocess with live output. This makes "
            "real Claude API calls (Haiku for tagging/labeling, Sonnet for synthesis) "
            "and, unless scraping is skipped, hits live external sites — it costs "
            "money and can take anywhere from under a minute (validate-only, one "
            "source) to several minutes (full corpus, fresh scrape)."
        )

        mode = st.radio("Scope", ["All sources (full corpus)", "Single source"], horizontal=True)
        run_source = None
        if mode == "Single source":
            run_source = st.selectbox("Source", config.SOURCES, format_func=lambda s: s.replace("_", " ").title())

        col_a, col_b, col_c = st.columns(3)
        skip_scrape = col_a.checkbox("Skip scraping", value=True, help="Reuse existing data/raw/*.jsonl instead of hitting live sources again.")
        from_stage_choice = col_b.selectbox("Start from stage", ["(beginning)"] + RUN_STAGE_OPTIONS, help="Resume partway — e.g. rerun just 'validate' without re-tagging.")
        tag_sample = col_c.number_input("Tag sample (0 = full)", min_value=0, value=0, step=10, help="Cap tagging to the first N items — a cheap sanity check before a full run.")

        confirmed = st.checkbox("I understand this makes real Claude API calls (and possibly live scrapes) and will incur cost.")
        run_clicked = st.button("▶ Run pipeline", type="primary", disabled=not confirmed)

        if run_clicked:
            cmd = build_pipeline_command(
                source=run_source,
                skip_scrape=skip_scrape,
                from_stage=None if from_stage_choice == "(beginning)" else from_stage_choice,
                tag_sample=tag_sample or None,
            )
            run_label = run_source.replace("_", " ").title() if run_source else "all sources"
            log_lines = []

            with st.status(f"Running pipeline — {run_label}...", expanded=True) as status:
                log_view = st.empty()
                env = {**os.environ, "PYTHONUNBUFFERED": "1"}
                process = subprocess.Popen(cmd, cwd=BASE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1, env=env)
                for line in process.stdout:
                    line = line.rstrip()
                    if line:
                        log_lines.append(line)
                        log_view.code("\n".join(log_lines[-40:]), language=None)
                returncode = process.wait()

                if returncode == 0:
                    status.update(label=f"Pipeline complete — {run_label}", state="complete", expanded=False)
                else:
                    status.update(label=f"Pipeline failed (exit {returncode}) — {run_label}", state="error", expanded=True)

            get_index.clear()  # underlying data files changed; force a fresh embed next time any scope is loaded

            st.session_state.last_run = {"source": run_source, "log": log_lines, "returncode": returncode}
            st.rerun()

        last = st.session_state.last_run
        if last:
            st.divider()
            label = last["source"].replace("_", " ").title() if last["source"] else "all sources"
            if last["returncode"] == 0:
                st.success(f"Last run — {label}: completed successfully.")
            else:
                st.error(f"Last run — {label}: failed (exit {last['returncode']}). See log below.")

            with st.expander("Full log", expanded=last["returncode"] != 0):
                st.code("\n".join(last["log"]), language=None)

            run_stats = compute_pipeline_stats(last["source"])
            run_validation = load_validation_report(last["source"])

            st.markdown(f"**Metrics for `{label}`:**")
            m1, m2, m3, m4 = st.columns(4)
            m1.metric("Tagged items", run_stats["tagged_count"])
            m2.metric("Themes", run_stats["theme_count"])
            m3.metric("Insights", run_stats["insight_count"])
            m4.metric("Questions covered", f"{run_stats['questions_covered']}/8")

            if run_validation:
                v1, v2, v3, v4 = st.columns(4)
                tri = run_validation["triangulation"]
                v1.metric("Triangulated", f"{tri['triangulated']}/{tri['total_insights']}")
                rating = run_validation["rating_correlation"]
                v2.metric("Rating-consistency", f"{rating['pass_rate']*100:.0f}%" if rating["pass_rate"] is not None else "n/a")
                cons = run_validation["self_consistency"]
                v3.metric("Self-consistency", f"{cons['avg_jaccard_agreement']:.2f}" if cons["avg_jaccard_agreement"] is not None else "n/a")
                ce = run_validation["counter_evidence"]
                ce_rate = sum(1 for c in ce if c.get("has_counter_evidence")) / len(ce) if ce else None
                v4.metric("Counter-evidence", f"{ce_rate*100:.0f}%" if ce_rate is not None else "n/a")

            st.caption("Switch the sidebar Scope selector to explore this run in Chat / Dashboard / Report.")
