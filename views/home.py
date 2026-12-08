"""Home: what Veridash does, who it is for, and why its numbers can be trusted."""

from __future__ import annotations

import base64

import streamlit as st

from ai.factcheck import check_text
from core.loader import file_hash
from core.samples import EXAMPLES
from core.settings import ASSETS_DIR, SUBHEAD
from ui.branding import icon
from ui.components import compare_table, esc, section_header
from ui.state import COMPARE_KEYS, cached_analysis, get_source, load_compare_example, load_example
from ui.theme import theme_mode
from ui.worksheet import worksheet_html

# Use cases: the question a team asks, what Veridash answers, and a one-click demo.
USE_CASES = [
    {
        "key": "retail",
        "icon": "store",
        "who": "Sales and retail",
        "question": "Which stores and products drive revenue, and is growth real?",
        "points": ["Monthly revenue trend with peaks called out",
                   "Which regions drove last month's change, and by how much",
                   "Bulk orders and outliers flagged before they skew averages"],
        "button": "Try the retail example",
    },
    {
        "key": "hr",
        "icon": "users",
        "who": "People and HR",
        "question": "Where is attrition highest, and what is different about those teams?",
        "points": ["Attrition rate by department against the company average",
                   "Satisfaction by role and salary band", "Missing survey answers counted, not hidden"],
        "button": "Try the HR example",
    },
    {
        "key": "portfolio",
        "icon": "trend",
        "who": "Finance and investments",
        "question": "Which holdings and sectors carry the portfolio?",
        "points": ["Market value by ticker and sector share",
                   "Sectors that moved the portfolio most last month",
                   "Very large positions and missing prices surfaced"],
        "button": "Try the portfolio example",
    },
    {
        "key": None,
        "icon": "table",
        "who": "Reporting and BI",
        "question": "Need a trustworthy first read before you build the real report?",
        "points": ["Health check with a practical fix for every issue",
                   "This month's export compared with last month's, record by record",
                   "Excel, PDF, Power BI and a web report, plus an audit trail of every number"],
        "button": "Analyze your own file",
    },
]

# The tour: one real screen per feature, with what it does and where to try it.
TOUR = [
    {
        "name": "Health check",
        "image": "health",
        "title": "Know whether the file is clean",
        "text": "A health score and grade, each issue in plain words, and a practical way to fix it. "
                "Problems are counted, never hidden.",
        "button": "Check the retail example",
        "action": ("analyze", "retail"),
    },
    {
        "name": "Charts",
        "image": "charts",
        "title": "Charts picked for your data",
        "text": "Trends, rankings, shares, what drove the latest change and how a typical year runs, each "
                "with one clear takeaway and the query behind it.",
        "button": "See the charts",
        "action": ("analyze", "retail"),
    },
    {
        "name": "Insights",
        "image": "insights",
        "title": "Insights you can verify",
        "text": "A short summary and key findings, written from computed results. Every number is matched "
                "to its source; hover a dotted number to see it.",
        "button": "Read the insights",
        "action": ("analyze", "retail"),
    },
    {
        "name": "Check any text",
        "image": "checker",
        "title": "Check anyone's numbers",
        "text": "Paste a paragraph from a report, an email or an AI chat. Numbers that do not match the "
                "file are flagged, with the reason.",
        "button": "Try the checker",
        "action": ("analyze", "retail"),
    },
    {
        "name": "Compare",
        "image": "compare",
        "title": "See what changed",
        "text": "Put last month's file next to this month's: the columns, the totals, the groups that "
                "moved and the records that changed.",
        "button": "Compare two months",
        "action": ("compare", "portfolio_months"),
    },
    {
        "name": "Exports",
        "image": "exports",
        "title": "Take it anywhere",
        "text": "A web report anyone can open, Excel with native charts, a PDF, a Power BI starter kit and "
                "an audit trail of every number.",
        "button": "See the exports",
        "action": ("analyze", "retail"),
    },
]


def _picture(name: str, dark: bool) -> str:
    """A tour picture as a data URI (the dark-mode capture when the visitor uses dark mode).

    Read from disk on every run (the files are small), so a deploy with new pictures shows them at once;
    a cache keyed only on the name would keep serving the old ones.
    """
    path = ASSETS_DIR / "tour" / f"{name}{'_dark' if dark else ''}.webp"
    return "data:image/webp;base64," + base64.b64encode(path.read_bytes()).decode("ascii")


def _open(action: tuple[str, str]) -> None:
    page, key = action
    if page == "compare":
        load_compare_example(key)
        st.switch_page("views/compare.py")
    load_example(key)
    st.switch_page("views/analyze.py")


COMPARISON = [
    ("Where the numbers come from", "Generated or summarized by the AI",
     "Computed by code, with the exact query shown next to every chart"),
    ("Checking AI text", "Taken on trust", "Every number fact-checked, and anything unmatched flagged"),
    ("Your data", "Uploaded to an account and stored in the cloud",
     "Kept in memory for your session and never stored; the AI never sees your rows"),
    ("A new month's file", "Rebuild the report and spot the differences by eye",
     "Compare two files: columns, totals, the groups that moved and the records that changed"),
    ("Getting started", "Sign-up first", "No sign-up, and it works without an AI key"),
    ("Taking results further", "Shared from inside their app",
     "A web report, Excel with native charts, a PDF, a Power BI starter kit and an audit trail"),
]

# Example sentence for the worksheet: two figures check out, one belongs to a different category.
DEMO_SENTENCE = "Revenue reached $785.3K. Electronics led with $209.1K, and revenue rose 19.6% last month."

ex = EXAMPLES["retail"]
data = ex.read_bytes()
analysis = cached_analysis(file_hash(data), ex.filename, None, None, None, None, True, data)

# Pick up where the visitor left off, if a file or a comparison is already open this session.
current = get_source()
pair = [st.session_state.get(k) for k in COMPARE_KEYS.values()]
if current is not None or all(pair):
    with st.container(key="card_resume"):
        note, go = st.columns([4, 1.3], vertical_alignment="center", gap="small")
        if current is not None:
            note.markdown(f"<p class='vd-resume'>You are working on <b>{esc(current.name)}</b>.</p>",
                          unsafe_allow_html=True)
            if go.button("Continue analysis", key="resume_analyze", icon=":material/arrow_forward:", width="stretch"):
                st.switch_page("views/analyze.py")
        else:
            note.markdown(f"<p class='vd-resume'>You are comparing <b>{esc(pair[0].name)}</b> with "
                          f"<b>{esc(pair[1].name)}</b>.</p>", unsafe_allow_html=True)
            if go.button("Continue comparing", key="resume_compare", icon=":material/arrow_forward:", width="stretch"):
                st.switch_page("views/compare.py")

st.write("")
# The hero sits on a deep navy band (grid texture, soft glows); the worksheet is the paper on it.
with st.container(key="vd_hero_band"):
    left, right = st.columns([1.3, 1], gap="large", vertical_alignment="center")
    with left:
        st.markdown(
            "<div class='vd-hero'><h1>Drop your data.<br>Trust every number.</h1>"
            f"<p>{esc(SUBHEAD)}</p></div>",
            unsafe_allow_html=True,
        )
        b1, b2, b3 = st.columns(3, gap="small")
        with b1:
            if st.button("Analyze your data", type="primary", width="stretch"):
                st.switch_page("views/analyze.py")
        with b2:
            if st.button("Compare two files", width="stretch"):
                st.switch_page("views/compare.py")
        with b3:
            if st.button("Try an example", width="stretch"):
                st.switch_page("views/examples.py")
        st.markdown(
            "<div class='vd-trust'><span>No sign-up</span><span>Files never stored</span>"
            "<span>Works without an AI key</span></div>",
            unsafe_allow_html=True,
        )
    with right:
        sentence = st.session_state.get("home_demo", DEMO_SENTENCE)
        st.markdown(worksheet_html(sentence, check_text(sentence, analysis.facts), "the retail example"),
                    unsafe_allow_html=True)
        st.text_input(
            "Edit the sentence, then press Enter",
            value=DEMO_SENTENCE,
            key="home_demo",
            max_chars=240,
            help="Every number is checked against what Veridash computed from the retail example.",
        )
        st.caption("Try changing $209.1K to $271.4K.")

section_header("See it at work", "Real screens from the bundled examples. Pick a feature to see it.")
names = [t["name"] for t in TOUR]
picked = st.segmented_control("Feature", names, default=names[0], key="home_tour", label_visibility="collapsed")
stop = next(t for t in TOUR if t["name"] == (picked or names[0]))
shot, words = st.columns([1.75, 1], gap="large", vertical_alignment="center")
# Keyed by the feature, so switching builds fresh elements and the fade-in plays.
with shot, st.container(key=f"tour_shot_{stop['image']}"):
    st.markdown(
        f"<div class='vd-shot'><img src='{_picture(stop['image'], theme_mode() == 'dark')}' "
        f"alt='{esc(stop['title'])}: a screen from Veridash'></div>",
        unsafe_allow_html=True,
    )
with words, st.container(key=f"tour_words_{stop['image']}"):
    st.markdown(f"<div class='vd-tour'><h3>{esc(stop['title'])}</h3><p>{esc(stop['text'])}</p></div>",
                unsafe_allow_html=True)
    if st.button(stop["button"], key=f"tour_go_{stop['image']}", type="primary"):
        _open(stop["action"])

section_header(
    "Answers for the questions teams actually ask",
    "Start from a realistic example in one click, or bring your own file.",
)
for row in (USE_CASES[:2], USE_CASES[2:]):
    cols = st.columns(2, gap="medium")
    for col, case in zip(cols, row, strict=True):
        with col, st.container(key=f"card-eqb_usecase_{case['key'] or 'own'}"):
            points = "".join(f"<li>{esc(p)}</li>" for p in case["points"])
            st.markdown(
                f"<div class='vd-usecase'><div class='vd-icon'>{icon(case['icon'])}</div>"
                f"<div class='who'>{esc(case['who'])}</div><div class='q'>{esc(case['question'])}</div>"
                f"<ul>{points}</ul></div>",
                unsafe_allow_html=True,
            )
            if st.button(case["button"], key=f"usecase_{case['key'] or 'own'}", width="stretch"):
                if case["key"]:
                    load_example(case["key"])
                st.switch_page("views/analyze.py")

section_header(
    "What makes Veridash different",
    "Most AI data tools ask you to trust their numbers. Veridash shows its work.",
)
compare_table("Many AI dashboard tools", "Veridash", COMPARISON)

st.write("")
with st.container(key="card_tested"):
    note, go = st.columns([4, 1.3], vertical_alignment="center", gap="medium")
    with note:
        st.markdown(
            "<p class='vd-tested'><b>Tested, not just promised.</b> We planted over a thousand wrong numbers "
            "and dozens of harmful queries to see what Veridash would catch. The results are public and "
            "re-checked on every update.</p>",
            unsafe_allow_html=True,
        )
    with go:
        if st.button("See the benchmark", key="home_benchmark", width="stretch"):
            st.switch_page("views/benchmark.py")

section_header("How it works", "From a raw file to a report you can share.")
STEPS = [
    ("Upload", "Drop in a CSV or Excel file, or start from an example."),
    ("Check", "See a health score and a plain list of what to fix."),
    ("Understand", "Read charts and insights, each traced to its query."),
    ("Share", "Download a web report, Excel, PDF or a Power BI kit."),
]
st.markdown(
    "<ol class='vd-steps'>"
    + "".join(f"<li><span class='dot' aria-hidden='true'>{i}</span><h4 aria-level='3'>{esc(t)}</h4><p>{esc(d)}</p></li>"
              for i, (t, d) in enumerate(STEPS, start=1))
    + "</ol>",
    unsafe_allow_html=True,
)
