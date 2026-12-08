"""Ask your data tab: natural-language questions (with a key) and a SQL box (always)."""

from __future__ import annotations

import streamlit as st

from ai.client import GeminiClient, resolve_api_key, resolve_model
from ai.nl2sql import AskResult, Starter, ask, example_questions, run_validated, starter_queries
from core.engine import QueryEngine
from core.formatting import file_stem, plural
from core.pipeline import Analysis
from core.settings import ASK_MAX_ROWS, CATEGORY_LABELS_FOR_AI
from ui.branding import icon
from ui.charts import PLOTLY_CONFIG, auto_figure, number_columns
from ui.components import badge_html, callout, esc
from ui.state import session_api_key

HISTORY_KEY = "vd_ask_history"
STARTER_KEY = "vd_starter_pick"


def answer_stem(question: str | None) -> str:
    """File name for a downloaded answer: its question, or a plain fallback for hand-written SQL."""
    return "veridash_answer" if not question or question == "Your SQL" else file_stem(question, "veridash_answer").lower()


def _render_result(res: AskResult, key: str) -> None:
    with st.container(key=f"card_ask_{key}"):
        if res.question:
            st.markdown(f"<p class='vd-chart-title' role='heading' aria-level='3'>{esc(res.question)}</p>", unsafe_allow_html=True)
        if res.explanation:
            st.markdown(f"<p class='vd-chart-insight'>{esc(res.explanation)}</p>", unsafe_allow_html=True)
        if res.sql:
            st.code(res.sql, language="sql")
        if res.error:
            callout(res.error, title="The query did not run", kind="error")
            return
        meta = [plural(len(res.data), "row"), f"{res.elapsed_ms:,.0f} ms"]
        if res.truncated:
            meta.append(f"truncated to {ASK_MAX_ROWS:,} rows")
        st.markdown("<div class='vd-badges'>" + "".join(badge_html(m, "slate") for m in meta) + "</div>",
                    unsafe_allow_html=True)
        fig = auto_figure(res.data)
        if fig is not None:
            st.plotly_chart(fig, theme=None, config=PLOTLY_CONFIG, key=f"ask_fig_{key}")
        st.dataframe(res.data, hide_index=True, height=min(360, 36 * (len(res.data) + 1) + 2),
                     column_config=number_columns(res.data))
        if not res.data.empty:
            # Named after the question, so two answers saved to one folder can be told apart.
            st.download_button("Download this answer", data=res.data.round(4).to_csv(index=False).encode("utf-8-sig"),
                               file_name=f"{answer_stem(res.question)}.csv", mime="text/csv",
                               icon=":material/download:",
                               type="tertiary", on_click="ignore", key=f"dl_ask_{key}")


def _locked(examples: list[str]) -> None:
    chips = "".join(f"<span class='vd-badge slate' style='margin:4px'>{esc(q)}</span>" for q in examples)
    st.markdown(
        f"<div class='vd-locked'><div class='vd-icon'>{icon('lock')}</div>"
        "<h4 aria-level='3'>Ask questions in plain English</h4>"
        "<p>Add a Gemini key in the sidebar to turn questions into SQL. Gemini sees only column names, "
        f"types, simple ranges and up to {CATEGORY_LABELS_FOR_AI} category labels per column, never your rows.</p>"
        f"<div style='margin-top:14px'>{chips}</div></div>",
        unsafe_allow_html=True,
    )


def _run_starter(analysis: Analysis, history: list[AskResult], starters: list[Starter]) -> None:
    """Callback: run the picked quick question, then clear the pick so it can be clicked again."""
    picked = st.session_state.get(STARTER_KEY)
    starter = next((s for s in starters if s.question == picked), None)
    if starter is not None:
        with QueryEngine(analysis.profile.df) as engine:
            history.insert(0, run_validated(engine, starter.sql, starter.question, starter.explanation))
        del history[5:]
    st.session_state[STARTER_KEY] = None


def _quick_questions(analysis: Analysis, history: list[AskResult]) -> None:
    starters = starter_queries(analysis.profile, analysis.selection)
    if not starters:
        return
    st.pills(
        "Quick questions (no key needed)",
        [s.question for s in starters],
        key=STARTER_KEY,
        on_change=_run_starter,
        args=(analysis, history, starters),
    )
    st.caption("Each one runs a ready-made SQL query, shown with its answer below.")
    st.write("")


def render(analysis: Analysis, file_key: str) -> None:
    """Render the Ask your data tab. History is kept per file for this session."""
    history: list[AskResult] = st.session_state.setdefault(HISTORY_KEY, {}).setdefault(file_key, [])
    examples = example_questions(analysis.selection)
    api_key, _ = resolve_api_key(session_api_key())
    _quick_questions(analysis, history)

    if api_key:
        client = GeminiClient(api_key, resolve_model(), st.session_state)
        picked = st.pills("Try an example", examples, key="vd_ask_pick")
        with st.form("vd_ask_form", clear_on_submit=False, border=False):
            question = st.text_input("Your question", value=picked or "", placeholder=examples[0],
                                     key="vd_question")
            submitted = st.form_submit_button("Ask", type="primary", disabled=client.calls_left <= 0)
        st.caption(f"Gemini writes one SELECT query; Veridash validates it and runs it on DuckDB. "
                   f"{plural(client.calls_left, 'AI call')} left this session.")
        if submitted and question.strip():
            with st.spinner("Writing and checking the query..."), QueryEngine(analysis.profile.df) as engine:
                history.insert(0, ask(client, engine, analysis.profile, question.strip()))
            del history[5:]
    else:
        _locked(examples)

    st.write("")
    with st.expander("Write SQL yourself (no key needed)", expanded=not api_key and not history):
        st.caption("Query the table named data with DuckDB SQL. The same safety checks apply: "
                   f"SELECT only, no file access, and at most {ASK_MAX_ROWS:,} rows.")
        default_sql = analysis.charts[0].sql if analysis.charts else "SELECT * FROM data"
        with st.form("vd_sql_form", border=False):
            sql = st.text_area("SQL", value=default_sql, height=180, key="vd_sql_text", label_visibility="collapsed")
            run = st.form_submit_button("Run query")
        if run:
            with QueryEngine(analysis.profile.df) as engine:
                history.insert(0, run_validated(engine, sql, question="Your SQL"))
            del history[5:]

    if history:
        st.write("")
        head, clear = st.columns([4, 1.2], vertical_alignment="center")
        head.markdown(f"<p class='vd-chart-title' role='heading' aria-level='3'>Answers <span class='vd-count'>{len(history)}</span></p>"
                      "<p class='vd-chart-insight'>Newest first. The last five for this file are kept for this "
                      "session.</p>", unsafe_allow_html=True)
        clear.button("Clear answers", key=f"vd_ask_clear_{file_key}", icon=":material/delete_sweep:",
                     type="tertiary", on_click=history.clear, width="stretch")
    for i, res in enumerate(history):
        st.write("")
        _render_result(res, f"{len(history) - i}")
