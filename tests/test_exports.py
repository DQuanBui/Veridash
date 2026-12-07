"""Tests for the Excel, PDF and Power BI exports."""

from __future__ import annotations

import io

import openpyxl
import pytest

from core.pipeline import analyze, prepare
from core.samples import EXAMPLES
from exports.excel import build_excel


@pytest.fixture(scope="module", params=list(EXAMPLES))
def analysis(request):
    ex = EXAMPLES[request.param]
    return analyze(prepare(ex.read_bytes(), ex.filename))


def test_excel_opens_and_has_expected_sheets(analysis):
    data = build_excel(analysis)
    wb = openpyxl.load_workbook(io.BytesIO(data))
    names = wb.sheetnames
    assert names[0] == "Summary"
    assert names[1] == "Profile"
    assert names[-1] == "Data"
    assert len(names) == 3 + len(analysis.charts)
    assert all(len(n) <= 31 for n in names)


def test_excel_data_sheet_is_a_full_table(analysis):
    wb = openpyxl.load_workbook(io.BytesIO(build_excel(analysis)))
    ws = wb["Data"]
    assert ws.max_row == analysis.profile.n_rows + 1
    assert [c.value for c in ws[1]] == list(analysis.profile.df.columns)
    assert "VeridashData" in ws.tables
    assert ws.freeze_panes == "A2"


def test_excel_has_native_charts(analysis):
    wb = openpyxl.load_workbook(io.BytesIO(build_excel(analysis)))
    chart_sheets = [wb[n] for n in wb.sheetnames[2:-1]]
    with_charts = [ws for ws in chart_sheets if ws._charts]
    non_heatmap = [c for c in analysis.charts if c.kind != "heatmap"]
    assert len(with_charts) == len(non_heatmap)


def test_excel_summary_mentions_health_and_verification(analysis):
    wb = openpyxl.load_workbook(io.BytesIO(build_excel(analysis)))
    text = " ".join(str(c.value) for row in wb["Summary"].iter_rows() for c in row if c.value)
    assert f"{analysis.health.score}/100" in text
    assert "Verified numbers:" in text
    assert "Rule-based" in text


def _pdf_pages(data: bytes) -> int:
    import re

    return len(re.findall(rb"/Type /Page\b", data))


def _awkward_text_analysis():
    import pandas as pd

    frame = pd.DataFrame({
        "region": ["=1+1", "=cmd|' /C calc'!A0", "@SUM(1)", "+44 20 7946", "-dash", "=> see note"] * 10,
        "note": ['=HYPERLINK("http://x.test","click")', "http://example.com/page", "=== header ===", "plain", "x", "y"] * 10,
        "amount": range(60),
    })
    return analyze(prepare(frame.to_csv(index=False).encode(), "awkward.csv"))


def test_excel_never_turns_file_text_into_formulas_or_links():
    """A cell from the upload that starts with "=" must arrive as text, not run when the report opens."""
    wb = openpyxl.load_workbook(io.BytesIO(build_excel(_awkward_text_analysis())))
    cells = [c for ws in wb for row in ws.iter_rows() for c in row if c.value is not None]
    assert not [c.coordinate for c in cells if c.data_type == "f"]
    assert not [c.coordinate for c in cells if c.hyperlink]
    data = wb["Data"]
    assert [data.cell(row=r, column=1).value for r in range(2, 8)] == [
        "=1+1", "=cmd|' /C calc'!A0", "@SUM(1)", "+44 20 7946", "-dash", "=> see note",
    ]
    assert data.cell(row=3, column=2).value == "http://example.com/page"


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Total value by 'quoted'", "01 Total value by 'quoted"),  # Excel rejects a name that ends with '
        ("'quoted' leads", "01 'quoted' leads"),  # an apostrophe inside is fine
        ("Share of total revenue by a long category name", "01 Share of total revenue by a"),  # 31 at most
        ("a [b] c: d? e* f/g\\h", "01 a b c d e fgh"),
        ("''", "01"),
    ],
)
def test_sheet_names_are_ones_excel_accepts(title, expected):
    from exports.excel import _sheet_name

    name = _sheet_name(1, title, set())
    assert name == expected
    assert len(name) <= 31 and not name.startswith("'") and not name.endswith("'")


def test_sheet_names_stay_unique():
    from exports.excel import _sheet_name

    used: set[str] = set()
    names = [_sheet_name(1, "Total value by 'quoted'", used) for _ in range(3)]
    assert len({n.lower() for n in names}) == 3
    assert all(len(n) <= 31 and not n.endswith("'") for n in names)


def test_excel_survives_quoted_and_very_long_column_names():
    import pandas as pd

    frame = pd.DataFrame({
        "'quoted'": ["'a'", "b'", "c"] * 20,
        ("a very long column name that goes on and on " * 4).strip(): ["x", "y", "z"] * 20,
        "another [bracketed] / slashed: name?*": range(60),
        "value": [i * 2.0 for i in range(60)],
    })
    analysis = analyze(prepare(frame.to_csv(index=False).encode(), "names.csv"))
    assert any("'quoted'" in chart.title for chart in analysis.charts)  # the case that used to fail
    wb = openpyxl.load_workbook(io.BytesIO(build_excel(analysis)))
    assert len(wb.sheetnames) == len(analysis.charts) + 3
    assert wb["Data"].max_row == 61


def test_pdf_has_two_to_four_pages(analysis):
    from exports.pdf import build_pdf

    data = build_pdf(analysis)
    assert data.startswith(b"%PDF")
    assert 2 <= _pdf_pages(data) <= 4


def test_powerbi_kit_contents(analysis):
    import zipfile

    from exports.powerbi import build_powerbi_kit

    zf = zipfile.ZipFile(io.BytesIO(build_powerbi_kit(analysis)))
    assert sorted(zf.namelist()) == ["QUICKSTART.md", "data.csv", "date_table.dax", "load_data.pq", "measures.dax"]
    csv_text = zf.read("data.csv").decode("utf-8")
    assert csv_text.splitlines()[0].split(",") == list(analysis.profile.df.columns)
    assert len(csv_text.strip().splitlines()) == analysis.profile.n_rows + 1
    m = zf.read("load_data.pq").decode()
    assert all(f'"{c}"' in m for c in analysis.profile.df.columns)
    assert f"Columns = {analysis.profile.n_cols}" in m
    dax = zf.read("measures.dax").decode()
    assert "Record Count = COUNTROWS ( Data )" in dax
    assert "% of Total =" in dax
    if analysis.selection.date_col:
        assert "SAMEPERIODLASTYEAR" in dax and "DATEADD" in dax and "Running" in dax
        assert "CALENDAR ( DATE (" in zf.read("date_table.dax").decode()
    if analysis.selection.metric:
        assert f"Data[{analysis.selection.metric}]" in dax
    assert "Five steps" in zf.read("QUICKSTART.md").decode()


def test_audit_trail_lists_every_fact_with_its_sql(analysis):
    from exports.audit import audit_table, build_audit_csv

    table = audit_table(analysis, analysis.rule_insights)
    assert len(table) == len(analysis.facts.facts)
    assert table["fact_id"].is_unique
    kpi_row = table[table["fact_id"] == "kpi.records"].iloc[0]
    assert kpi_row["sql"].startswith("SELECT COUNT(*)")
    for chart in analysis.charts:
        rows = table[table["source"] == chart.key]
        assert (rows["sql"] == chart.sql).all()
    # Python-computed facts say where they came from instead of showing SQL.
    health = table[table["source"] == "health"]
    assert (health["sql"] == "").all() and health["computed_by"].str.startswith("Health check").all()
    # Every fact the rule insights cite is marked.
    cited = set(table.loc[table["cited_in_insights"] == "yes", "fact_id"])
    assert cited == analysis.rule_insights.cited_ids() & set(table["fact_id"])
    assert build_audit_csv(analysis).startswith("\ufefffact_id,label".encode())


def test_data_tab_downloads(analysis):
    from ui.tabs.data_tab import data_dictionary, to_csv_bytes

    dictionary = data_dictionary(analysis.profile.columns)
    assert list(dictionary["column"]) == [c.name for c in analysis.profile.columns]
    assert {"type", "missing_pct", "distinct_values", "summary"} <= set(dictionary.columns)
    text = to_csv_bytes(analysis.profile.df.head(3), analysis.profile.columns).decode("utf-8-sig")
    lines = text.splitlines()
    assert len(lines) == 4 and lines[0].split(",")[0] == analysis.profile.columns[0].name
    if "date" in analysis.profile.df:
        assert " 00:00:00" not in text  # date-only columns keep a plain date


def test_column_profile_can_be_reached_by_keyboard_and_stacked_on_a_phone(analysis):
    from ui.tabs.data_tab import profile_table_html

    html = profile_table_html(analysis.profile.columns)
    # A scrolling region needs a tab stop and a name, or keyboard users cannot reach the columns below.
    assert html.startswith("<div class='vd-table-wrap' tabindex='0' role='region' aria-label='Column profile'>")
    assert "<table class='vd-table profile'>" in html
    n = len(analysis.profile.columns)
    for cell in ("name", "type", "complete", "num", "wrap", "notes"):
        assert html.count(f"<td class='{cell}'>") == n, cell
    # On a phone the header row is hidden, so these two cells carry their own label.
    assert html.count("<span class='lbl'>Complete</span>") == n
    assert html.count("<span class='lbl'>Distinct values</span>") == n


def test_column_profile_escapes_names_and_values():
    import pandas as pd

    from ui.tabs.data_tab import profile_table_html

    frame = pd.DataFrame({"<b>bold</b>": ["<i>x</i>", "y"] * 10, "n": range(20)})
    html = profile_table_html(analyze(prepare(frame.to_csv(index=False).encode(), "x.csv")).profile.columns)
    assert "<b>bold</b>" not in html.replace("<b>&lt;b&gt;bold&lt;/b&gt;</b>", "")
    assert "&lt;i&gt;x&lt;/i&gt;" in html


def test_html_report_is_self_contained_and_verified(analysis):
    import re

    from exports.html_report import build_html_report

    doc = build_html_report(analysis).decode("utf-8")
    assert doc.startswith("<!doctype html>")
    assert "<script" not in doc.lower()  # no JavaScript at all
    assert not re.search(r'(src|href)="(https?:)?//(?!veridash\.streamlit\.app)', doc)  # nothing loaded from outside
    assert doc.count("<svg") >= min(len(analysis.charts), 6)
    total = re.search(r"Verified numbers: (\d+)/(\d+)", doc)
    assert total and total.group(1) == total.group(2)  # rule-based text always verifies
    # every link to a fact has a matching row
    for target in set(re.findall(r'href="#(fact-[^"]+)"', doc)):
        assert f'id="{target}"' in doc


def test_html_report_escapes_file_content():
    import pandas as pd

    from core.pipeline import analyze, prepare
    from exports.html_report import build_html_report

    df = pd.DataFrame({"team<script>": ["<i>A</i>", "B", "C"] * 10, "sales": range(30)})
    a = analyze(prepare(df.to_csv(index=False).encode(), "evil<img>.csv"))
    doc = build_html_report(a).decode("utf-8")
    assert "<script>" not in doc and "<img>" not in doc and "<i>A</i>" not in doc
    assert "&lt;i&gt;A&lt;/i&gt;" in doc


def test_html_report_marks_unverified_numbers():
    from core.facts import Fact, FactPack
    from exports.html_report import linked_text

    pack = FactPack({}, [], [Fact("kpi.metric", "Total", 100.0, "number", "kpi")])
    from ai.factcheck import check_text

    text = "Total is 100 but not 250."
    out = linked_text(text, check_text(text, pack), pack)
    assert 'href="#fact-kpi-metric"' in out
    assert 'class="bad"' in out and "(not verified)" in out
