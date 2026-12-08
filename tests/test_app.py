"""Smoke tests for every page with Streamlit's AppTest (no API key)."""

from __future__ import annotations

import pytest
from streamlit.testing.v1 import AppTest

from core.samples import EXAMPLES

PAGES = ["views/home.py", "views/analyze.py", "views/compare.py", "views/examples.py", "views/benchmark.py",
         "views/guide.py"]


def _app() -> AppTest:
    return AppTest.from_file("../app.py", default_timeout=120)


@pytest.mark.parametrize("page", PAGES)
def test_page_renders_without_errors(page):
    at = _app().run()
    at.switch_page(page).run()
    assert not at.exception, at.exception
    assert not at.error, [e.value for e in at.error]


@pytest.mark.parametrize("example", [e.title for e in EXAMPLES.values()])
def test_analyze_each_example_end_to_end(example):
    at = _app().run()
    at.switch_page("views/analyze.py").run()
    key = next(k for k, e in EXAMPLES.items() if e.title == example)
    at.button(key=f"start_{key}").click().run()
    assert not at.exception, at.exception
    assert len(at.tabs) == 6
    # Overview metrics rendered and the locked Ask state is shown without a key
    assert any(m.label == "Rows" for m in at.metric)
    assert any(e.label.startswith("Write SQL yourself") for e in at.expander)


def test_change_file_menu_switches_example():
    at = _app().run()
    at.switch_page("views/analyze.py").run()
    at.button(key="start_retail").click().run()
    at.button(key="swap_portfolio").click().run()
    assert not at.exception, at.exception
    assert any("investment_portfolio.csv" in m.value for m in at.markdown)
    at.button(key="vd_start_over").click().run()
    assert any(b.key == "start_hr" for b in at.button)


def test_benchmark_page_shows_published_scores():
    from bench.__main__ import load

    at = _app().run()
    at.switch_page("views/benchmark.py").run()
    assert not at.exception, at.exception
    html = " ".join(m.value for m in at.markdown)
    assert f"{load()['factcheck']['catch_pct']}%" in html
    assert "Another group&#x27;s number" in html or "Another group's number" in html


def test_compare_page_with_two_files():
    import pandas as pd

    from ui.state import Source

    ids = [f"E{i:04d}" for i in range(60)]
    before = pd.DataFrame({"employee_id": ids[:50], "team": ["A", "B"] * 25,
                           "salary": [50_000.0 + 100 * i for i in range(50)]})
    after = pd.DataFrame({"employee_id": ids[10:], "team": ["A", "B", "C", "D"] * 12 + ["A", "B"],
                          "salary": [52_000.0 + 100 * i for i in range(50)], "level": ["L1", "L2"] * 25})
    at = _app().run()
    at.session_state["vd_cmp_before"] = Source("jan.csv", before.to_csv(index=False).encode(), "upload")
    at.session_state["vd_cmp_after"] = Source("feb.csv", after.to_csv(index=False).encode(), "upload")
    at.switch_page("views/compare.py").run()
    assert not at.exception, at.exception
    html = " ".join(m.value for m in at.markdown)
    assert "What changed" in html and "Verified numbers: " in html
    assert "added (level)" in html
    assert any(m.label == "New" and m.value == "10" for m in at.metric)


def test_compare_says_how_each_file_was_read():
    """A total row in one file and not the other would look like a change in the data."""
    from ui.state import Source

    rows = "".join(f"r{i % 4},{i},{i * 2.5}\n" for i in range(1, 31))
    january = f"region,units,revenue\n{rows}".encode()
    february = f"Sales report,,\n\nregion,units,revenue\n{rows}Total,465,1162.5\n".encode()
    at = _app().run()
    at.session_state["vd_cmp_before"] = Source("jan.csv", january, "upload")
    at.session_state["vd_cmp_after"] = Source("feb.csv", february, "upload")
    at.switch_page("views/compare.py").run()
    assert not at.exception, at.exception
    notes = next(m.value for m in at.markdown if "vd-readnotes" in m.value)
    assert "<b>After, feb.csv:</b>" in notes and "Before, jan.csv" not in notes  # only the file with something to say
    assert "Skipped 2 rows above the header" in notes and "Left out the last row" in notes
    # With both read properly, the two files hold the same 30 rows.
    rows_card = next(m.value for m in at.markdown if "vd-kpi" in m.value and ">Rows<" in m.value)
    assert ">30<" in rows_card and "Same as before" in rows_card


def test_compare_names_the_file_that_failed():
    from ui.state import Source

    at = _app().run()
    at.session_state["vd_cmp_before"] = Source("jan.csv", b"a,b\n1,2\n3,4\n", "upload")
    at.session_state["vd_cmp_after"] = Source("feb.csv", b"a,b,c\n", "upload")
    at.switch_page("views/compare.py").run()
    assert not at.exception, at.exception
    html = " ".join(m.value for m in at.markdown)
    assert "A file could not be read" in html
    assert "feb.csv (the after file): The file has column headers but no data rows." in html


def test_compare_example_buttons():
    at = _app().run()
    at.switch_page("views/compare.py").run()
    at.button(key="cmp_ex_portfolio_months").click().run()
    assert not at.exception, at.exception
    html = " ".join(m.value for m in at.markdown)
    assert "portfolio_2024_12.csv" in html and "What changed" in html
    at.button(key="cmp_reset").click().run()
    assert any(b.key == "cmp_ex_retail_years" for b in at.button)


def test_check_any_text_on_the_insights_tab():
    at = _app().run()
    at.switch_page("views/analyze.py").run()
    at.button(key="start_retail").click().run()
    area = next(t for t in at.text_area if t.key.startswith("vd_check_text_"))
    area.input("Electronics comes to $209.1K, total revenue is $785.3K and it rose 99.9%.").run()
    assert not at.exception, at.exception
    html = " ".join(m.value for m in at.markdown)
    assert "Verified numbers: 1/3" in html
    table = next(d.value for d in at.dataframe if "Computed value" in d.value.columns)
    assert list(table["Status"]) == ["Wrong group", "Verified", "Not found"]
    assert "is the figure for Apparel, not Electronics" in html


def test_home_worksheet_rechecks_an_edited_sentence():
    at = _app().run()
    html = " ".join(m.value for m in at.markdown)
    assert "2 of 3 numbers check out." in html
    at.text_input(key="home_demo").input(
        "Revenue reached $785.3K. Electronics led with $271.4K, and revenue rose 19.6% last month."
    ).run()
    assert not at.exception, at.exception
    assert "Every number checks out." in " ".join(m.value for m in at.markdown)


def test_home_tour_switches_and_opens_compare():
    at = _app().run()
    tour = at.button_group(key="home_tour") if hasattr(at, "button_group") else None
    if tour is None:  # older AppTest: drive it through session state
        at.session_state["home_tour"] = "Compare"
    else:
        tour.set_value("Compare")
    at.run()
    assert not at.exception, at.exception
    assert "See what changed" in " ".join(m.value for m in at.markdown)
    at.button(key="tour_go_compare").click().run()
    assert not at.exception, at.exception
    assert at.session_state["vd_cmp_after"].name == "portfolio_2024_12.csv"


def test_home_offers_to_resume_an_open_file():
    at = _app().run()
    assert not any(b.key == "resume_analyze" for b in at.button)
    at.switch_page("views/analyze.py").run()
    at.button(key="start_hr").click().run()
    at.switch_page("views/home.py").run()
    assert not at.exception, at.exception
    assert "hr_workforce.xlsx" in " ".join(m.value for m in at.markdown)
    assert any(b.key == "resume_analyze" for b in at.button)


def test_actions_are_confirmed_with_a_toast():
    at = _app().run()
    at.switch_page("views/analyze.py").run()
    at.button(key="start_portfolio").click().run()
    assert not at.exception, at.exception
    assert any("Opened the example: Investment portfolio" in t.value for t in at.toast)
    at.button(key="vd_start_over").click().run()
    assert any("Cleared" in t.value for t in at.toast)


def test_start_here_guide_can_be_dismissed():
    at = _app().run()
    at.switch_page("views/analyze.py").run()
    at.button(key="start_retail").click().run()
    assert "Check the health score." in " ".join(m.value for m in at.markdown)
    at.button(key="vd_start_here_close").click().run()
    assert not at.exception, at.exception
    assert "Check the health score." not in " ".join(m.value for m in at.markdown)


def test_sidebar_settings_reset_to_automatic():
    at = _app().run()
    at.switch_page("views/analyze.py").run()
    at.button(key="start_retail").click().run()
    grain = next(sb for sb in at.selectbox if sb.key and sb.key.startswith("vd_grain_"))
    auto = grain.value
    grain.set_value("quarter" if auto != "quarter" else "week").run()
    reset = next(b for b in at.button if b.key and b.key.startswith("vd_reset_"))
    reset.click().run()
    assert not at.exception, at.exception
    assert next(sb for sb in at.selectbox if sb.key and sb.key.startswith("vd_grain_")).value == auto
    assert not any(b.key and b.key.startswith("vd_reset_") for b in at.button)


def test_guide_questions_can_be_searched():
    at = _app().run()
    at.switch_page("views/guide.py").run()
    total = len(at.expander)
    at.text_input(key="vd_faq_search").input("compare").run()
    assert not at.exception, at.exception
    labels = [e.label for e in at.expander]
    assert len(labels) < total and any("compare" in label.lower() for label in labels)
    at.text_input(key="vd_faq_search").input("privacy").run()
    assert any("Where does my file go" in e.label for e in at.expander)
    at.text_input(key="vd_faq_search").input("zzzz").run()
    assert any("No question matches" in c.value for c in at.caption)


def test_a_broken_file_explains_what_to_do_next():
    from ui.state import Source

    at = _app().run()
    at.session_state["vd_source"] = Source("empty.csv", b"", "upload")
    at.switch_page("views/analyze.py").run()
    assert not at.exception, at.exception
    assert "This file could not be loaded" in " ".join(m.value for m in at.markdown)
    at.button(key="vd_fail_example").click().run()
    assert at.session_state["vd_source"].name == "retail_sales.csv"


def _workbook(sheets: dict) -> bytes:
    import io

    import pandas as pd

    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        for name, frame in sheets.items():
            pd.DataFrame(frame).to_excel(writer, sheet_name=name, index=False)
    return buf.getvalue()


def test_a_workbook_opens_on_the_sheet_that_holds_the_table():
    from ui.state import Source

    data = _workbook({
        "Cover": {},
        "Sales": {"region": ["N", "S", "E", "W"] * 6, "units": list(range(24))},
        "Costs": {"team": ["a", "b"] * 6, "cost": list(range(12))},
    })
    at = _app().run()
    at.session_state["vd_source"] = Source("book.xlsx", data, "upload")
    at.switch_page("views/analyze.py").run()
    assert not at.exception, at.exception
    assert len(at.tabs) == 6
    menu = next(sb for sb in at.selectbox if sb.key and sb.key.startswith("vd_sheet_"))
    assert menu.value == "Sales"
    assert any("'Cover' has no table" in c.value for c in at.caption)

    menu.set_value("Costs").run()
    assert not at.exception, at.exception
    assert any("12 rows" in m.value for m in at.markdown)


def test_an_empty_sheet_is_not_a_dead_end():
    from ui.state import Source

    data = _workbook({"Sales": {"region": ["N", "S"] * 6, "units": list(range(12))}, "Notes": {}})
    at = _app().run()
    at.session_state["vd_source"] = Source("book.xlsx", data, "upload")
    at.switch_page("views/analyze.py").run()
    next(sb for sb in at.selectbox if sb.key and sb.key.startswith("vd_sheet_")).set_value("Notes").run()
    assert not at.exception, at.exception
    assert "The sheet &#x27;Notes&#x27; has no rows of data" in " ".join(m.value for m in at.markdown)

    retry = next(sb for sb in at.selectbox if sb.label == "Try another sheet")
    retry.set_value("Sales").run()
    assert not at.exception, at.exception
    assert len(at.tabs) == 6


def test_a_file_of_label_numbers_counts_records_and_still_lets_you_pick():
    import pandas as pd

    from ui.state import Source

    frame = pd.DataFrame({"year": [2021, 2022, 2023, 2024] * 12, "zip": [10001 + i for i in range(48)],
                          "team": list("abcd") * 12})
    at = _app().run()
    at.session_state["vd_source"] = Source("labels.csv", frame.to_csv(index=False).encode(), "upload")
    at.switch_page("views/analyze.py").run()
    assert not at.exception, at.exception
    metric = next(sb for sb in at.selectbox if sb.key and sb.key.startswith("vd_metric_"))
    assert metric.value is None and metric.options[0] == "Record count"
    assert any("Metric: Records" in m.value for m in at.markdown)
    assert not any(b.key and b.key.startswith("vd_reset_") for b in at.button)  # this is the automatic choice

    metric.set_value("year").run()
    assert not at.exception, at.exception
    assert any("Metric: Year" in m.value for m in at.markdown)


def test_a_rate_limited_ai_request_falls_back_and_offers_to_try_again(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key-never-sent")
    at = _app().run()
    # The first run in a process reloads the project's modules (ui.freshness), so the client is
    # patched only now: patched earlier, the app would import a fresh, unpatched copy.
    from ai.client import AIError, GeminiClient

    def rate_limited(*_args):
        raise AIError("Gemini's rate limit was reached. Try again in about 30 seconds.")

    monkeypatch.setattr(GeminiClient, "generate_json", rate_limited)
    at.switch_page("views/analyze.py").run()
    at.button(key="start_retail").click().run()
    next(b for b in at.button if b.label == "Write AI insights with Gemini").click().run()
    assert not at.exception, at.exception
    html = " ".join(m.value for m in at.markdown)
    assert "The AI insights did not come through." in html
    assert "Try again in about 30 seconds. Showing rule-based insights instead." in html
    assert "Rule-based" in html and "Verified numbers: " in html  # the page still has its insights
    retry = next(b for b in at.button if b.label == "Try again")
    assert not retry.disabled


def test_an_open_file_has_headings_a_screen_reader_can_jump_between():
    at = _app().run()
    at.switch_page("views/analyze.py").run()
    at.button(key="start_retail").click().run()
    html = " ".join(m.value for m in at.markdown)
    assert "role='heading' aria-level='2'>retail_sales.csv</span>" in html  # the file is the page heading
    import re

    titles = re.findall(r"<p class=['\"]vd-chart-title['\"][^>]*>", html)
    assert len(titles) >= 15 and all("role=" in t and "aria-level=" in t for t in titles)
    assert "<h4 aria-level='3'>Ask questions in plain English</h4>" in html  # no level is skipped


def test_each_chart_offers_its_data_as_csv():
    at = _app().run()
    at.switch_page("views/analyze.py").run()
    at.button(key="start_retail").click().run()
    assert not at.exception, at.exception
    ids = " ".join(el.proto.id for el in at.get("download_button"))
    assert "dl_chart_chart_trend" in ids and "dl_chart_chart_top" in ids


def test_benchmark_page_summarizes_in_words():
    at = _app().run()
    at.switch_page("views/benchmark.py").run()
    assert not at.exception, at.exception
    summary = next(m.value for m in at.markdown if "In short:" in m.value)
    assert "never flagged a correct one" in summary and "blocked every harmful query" in summary


def test_headline_numbers_show_direction_and_a_trend():
    from ui.components import tone_of

    assert (tone_of(19.6), tone_of(-3.2), tone_of(0), tone_of(None)) == ("up", "down", None, None)
    at = _app().run()
    at.switch_page("views/analyze.py").run()
    at.button(key="start_retail").click().run()
    html = " ".join(m.value for m in at.markdown)
    assert 'class="value up"' in html and "(up)" in html  # direction is also read out
    assert 'class="vd-spark"' in html


def test_examples_page_opens_a_comparison():
    at = _app().run()
    at.switch_page("views/examples.py").run()
    at.button(key="cmpex_go_retail_years").click().run()
    assert not at.exception, at.exception
    assert at.session_state["vd_cmp_before"].name == "retail_sales_2023.csv"


def test_insights_can_be_copied_as_plain_text():
    from core.pipeline import analyze, prepare
    from core.samples import EXAMPLES
    from ui.tabs.insights_tab import insights_as_text

    ex = EXAMPLES["retail"]
    text = insights_as_text(analyze(prepare(ex.read_bytes(), ex.filename)).rule_insights)
    assert text.startswith("Summary\n- ") and "\nKey findings\n- " in text
    assert "<" not in text  # plain text, no markup
    assert text.rstrip().endswith("Every number was checked against the data.")


def test_ask_answers_can_be_downloaded_and_cleared():
    at = _app().run()
    at.switch_page("views/analyze.py").run()
    at.button(key="start_retail").click().run()
    at.button_group(key="vd_starter_pick").set_value(at.button_group(key="vd_starter_pick").options[0]).run()
    assert not at.exception, at.exception
    ids = " ".join(el.proto.id for el in at.get("download_button"))
    assert "dl_ask_1" in ids
    clear = next(b for b in at.button if b.key and b.key.startswith("vd_ask_clear_"))
    clear.click().run()
    assert not any(b.key and b.key.startswith("vd_ask_clear_") for b in at.button)
