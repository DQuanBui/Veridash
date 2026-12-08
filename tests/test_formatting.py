"""Tests for core.formatting: every number, period and label the app prints goes through it."""

from __future__ import annotations

import math

import pandas as pd
import pytest

from ai.factcheck import check_text
from core.facts import Fact, FactPack
from core.formatting import (
    compact,
    currency_kind,
    currency_symbol,
    file_stem,
    fmt_period,
    fmt_signed_pct,
    fmt_value,
    hint_matches,
    human_bytes,
    join_names,
    metric_kind,
    name_words,
    plural,
    pretty,
    unit_label,
)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (0, "0"), (12.34, "12.34"), (12.0, "12"), (999.99, "999.99"), (1_234, "1,234"), (99_999, "99,999"),
        (123_456, "123.5K"), (999_949, "999.9K"), (1_234_567, "1.23M"), (4_560_000_000, "4.56B"),
        (-1_234, "-1,234"), (-123_456, "-123.5K"),
    ],
)
def test_compact(value, expected):
    assert compact(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (999_950, "1.00M"), (999_970, "1.00M"), (999_999.9, "1.00M"),  # was 1,000.0K
        (999_995_000, "1.00B"), (999_999_999, "1.00B"),  # was 1,000.00M
        (-999_970, "-1.00M"),
        (2_500_000_000_000, "2,500.00B"),  # there is no larger unit
    ],
)
def test_compact_picks_the_unit_after_rounding(value, expected):
    assert compact(value) == expected


@pytest.mark.parametrize(
    ("value", "kind", "expected"),
    [
        (785_312.4, "currency", "$785.3K"), (-41.5, "currency", "-$41.50"), (34.56, "percent", "34.6%"),
        (1_204.4, "int", "1,204"), (0.876, "ratio", "0.88"), (12.5, "number", "12.50"), (7, "number", "7"),
    ],
)
def test_fmt_value_kinds(value, kind, expected):
    assert fmt_value(value, kind) == expected


@pytest.mark.parametrize(
    ("value", "kind", "expected"),
    [
        (-0.001, "number", "0"), (-0.004, "currency", "$0"), (-0.04, "percent", "0.0%"), (-0.004, "ratio", "0.00"),
        (-0.4, "int", "0"), (-0.05, "percent", "-0.1%"), (-0.006, "ratio", "-0.01"),
    ],
)
def test_a_value_that_rounds_to_zero_has_no_minus_sign(value, kind, expected):
    assert fmt_value(value, kind) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [(12.34, "+12.3%"), (-3.21, "-3.2%"), (1234.5, "+1,234.5%"), (0, "0.0%"), (0.04, "0.0%"), (-0.04, "0.0%")],
)
def test_fmt_signed_pct(value, expected):
    assert fmt_signed_pct(value) == expected


@pytest.mark.parametrize("value", [None, math.nan, math.inf, -math.inf, pd.NA, pd.NaT, "n/a"])
def test_missing_and_infinite_values_are_not_available(value):
    assert compact(value) == fmt_signed_pct(value) == "n/a"
    assert {fmt_value(value, kind) for kind in ("currency", "percent", "int", "ratio", "number")} == {"n/a"}


_MAGNITUDES = [0.004, 0.5, 7, 99.995, 999.996, 1_000, 12_345.6, 99_999.6, 100_000, 999_949, 999_950, 999_999.9,
               1_000_000, 123_456_789, 999_994_999, 999_995_000, 1_000_000_000, 8_765_432_100]


@pytest.mark.parametrize("kind", ["currency", "number", "percent", "int", "ratio"])
@pytest.mark.parametrize("sign", [1, -1])
def test_everything_the_formatter_prints_passes_the_fact_check(kind, sign):
    """The promise in the module docstring, checked across every unit boundary."""
    for magnitude in _MAGNITUDES:
        value = sign * magnitude
        pack = FactPack(dataset={}, schema=[], facts=[Fact("kpi.metric", "Metric", value, kind, "kpi")])
        shown = fmt_value(value, kind)
        claims = check_text(f"The figure is {shown}.", pack)
        assert claims and all(c.verified for c in claims), (value, kind, shown)
        assert not shown.startswith(("-0 ", "-$0 ")) and shown not in ("-0", "-$0", "-0.0%", "-0.00"), shown
        assert "1,000.0K" not in shown and "1,000.00M" not in shown, shown


@pytest.mark.parametrize("value", [0.04, -0.04, 0.0, 12.3, -12.3, 1234.5])
def test_signed_changes_pass_the_fact_check(value):
    pack = FactPack(dataset={}, schema=[], facts=[Fact("trend.change_pct", "Change", value, "percent", "trend")])
    claims = check_text(f"It changed {fmt_signed_pct(value)}.", pack)
    assert claims and all(c.verified for c in claims), fmt_signed_pct(value)


@pytest.mark.parametrize(
    ("grain", "expected"),
    [("day", "2024-05-06"), ("week", "week of 2024-05-06"), ("month", "May 2024"), ("quarter", "Q2 2024")],
)
def test_fmt_period(grain, expected):
    assert fmt_period("2024-05-06", grain) == expected


@pytest.mark.parametrize(
    ("name", "unit", "expected"),
    [
        ("anything", "percent", "percent"), ("anything", "currency", "currency"), ("Total Revenue", None, "currency"),
        ("unit_price", None, "currency"), ("headcount", None, "number"), ("satisfaction", None, "number"),
    ],
)
def test_metric_kind(name, unit, expected):
    assert metric_kind(name, unit) == expected


def test_plural_and_pretty():
    assert plural(1, "issue") == "1 issue"
    assert plural(0, "issue") == "0 issues"
    assert plural(4_200, "row") == "4,200 rows"
    assert plural(2, "category", "categories") == "2 categories"
    assert pretty("unit_price") == "Unit price"
    assert pretty("  already Nice ") == "Already Nice"
    assert pretty("") == ""


@pytest.mark.parametrize(
    ("names", "expected"),
    [
        ([], ""), (["a"], "a"), (["a", "b"], "a and b"), (["a", "b", "c"], "a, b and c"),
        (["a", "b", "c", "d", "e"], "a, b, c and 2 more"),
    ],
)
def test_join_names(names, expected):
    assert join_names(names) == expected


@pytest.mark.parametrize(
    ("size", "expected"),
    [(0, "0 B"), (512, "512 B"), (1536, "1.5 KB"), (5 * 1024**2, "5.0 MB"), (3 * 1024**3, "3.0 GB"), (2048 * 1024**3, "2,048.0 GB")],
)
def test_human_bytes(size, expected):
    assert human_bytes(size) == expected


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("unit_price", ["unit", "price"]), ("Unit Price", ["unit", "price"]), ("unitPrice", ["unit", "price"]),
        ("TotalSalesUSD", ["total", "sales", "usd"]), ("net-revenue.2024", ["net", "revenue", "2024"]), ("", []),
    ],
)
def test_name_words(name, expected):
    assert name_words(name) == expected


@pytest.mark.parametrize(
    ("name", "hint"),
    [
        ("revenue", "revenue"), ("net_revenue_usd", "revenue"), ("TotalSales", "sales"), ("test_scores", "score"),
        ("salaries", "salary"), ("portfolio_market_value", "market_value"),
        ("unitprice", "price"), ("totalrevenue", "revenue"), ("revenue2024", "revenue"),  # written as one word
    ],
)
def test_hint_matches_whole_words(name, hint):
    assert hint_matches(name, hint)


@pytest.mark.parametrize(
    ("name", "hint"),
    [
        ("page_views", "age"), ("mileage", "age"), ("feedback_score", "fee"), ("coffee_cups", "fee"),
        ("generated_leads", "rate"), ("operating_hours", "rating"), ("evaluation_notes", "value"),
        ("capacity_band", "city"), ("market_share", "market_value"), ("value_of_market", "market_value"),
        ("costcenter", "cost"),  # a short hint is not guessed at the start of a run-together name
    ],
)
def test_hint_does_not_match_letters_inside_another_word(name, hint):
    assert not hint_matches(name, hint)


@pytest.mark.parametrize("name", ["feedback_score", "coffee_cups", "basis_points", "payload_size", "evaluation_score"])
def test_a_score_is_not_shown_in_dollars(name):
    """These contain "fee", "basis", "pay" or "value" as letters, which used to make them currency."""
    assert metric_kind(name) == "number"


@pytest.mark.parametrize("name", ["net_revenue_usd", "TotalSales", "base_pay", "late_fees", "cost_basis", "unitprice"])
def test_money_columns_are_still_recognised(name):
    assert metric_kind(name) == "currency"


@pytest.mark.parametrize(
    ("value", "kind", "expected"),
    [
        (785_312.4, "currency:€", "€785.3K"), (-41.5, "currency:£", "-£41.50"), (120_000, "currency:¥", "¥120.0K"),
        (5, "currency", "$5"), (-0.001, "currency:€", "€0"),
    ],
)
def test_money_keeps_the_symbol_of_the_file(value, kind, expected):
    assert fmt_value(value, kind) == expected


def test_currency_kind_helpers():
    assert [currency_symbol(k) for k in ("currency", "currency:€", "percent", "number", None)] == ["$", "€", None, None, None]
    assert [currency_kind(s) for s in ("$", None, "€", "£")] == ["currency", "currency", "currency:€", "currency:£"]
    assert [unit_label(u) for u in ("currency", "currency:€", "percent", None)] == ["currency", "currency (€)", "percent", ""]
    assert metric_kind("anything", "currency:£") == "currency:£"
    assert metric_kind("revenue") == "currency"  # money by name alone stays in dollars


@pytest.mark.parametrize("kind", ["currency:€", "currency:£", "currency:¥"])
@pytest.mark.parametrize("sign", [1, -1])
def test_other_currencies_pass_the_fact_check(kind, sign):
    for magnitude in _MAGNITUDES:
        value = sign * magnitude
        pack = FactPack(dataset={}, schema=[], facts=[Fact("kpi.metric", "Metric", value, kind, "kpi")])
        claims = check_text(f"The figure is {fmt_value(value, kind)}.", pack)
        assert claims and all(c.verified for c in claims), (value, kind, fmt_value(value, kind))


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("retail_sales.csv", "retail_sales"),
        ("doanh thu tháng 3.csv", "doanh_thu_tháng_3"),  # accented letters used to become underscores
        ("données_été.XLSX", "données_été"),
        ("销售数据.xlsx", "销售数据"),
        ("Q3 report (final) v2.xlsx", "Q3_report_final_v2"),
        ("report.final.2024.csv", "report_final_2024"),
        ("a/b|c:d*e?.csv", "a_b_c_d_e"),  # nothing a file system refuses
        ("What are the top 5 values of category?", "What_are_the_top_5_values_of_category"),
        ("....", "veridash"),
        ("", "veridash"),
    ],
)
def test_file_stem(name, expected):
    assert file_stem(name) == expected


def test_file_stem_is_short_and_takes_a_fallback():
    assert len(file_stem("x" * 200 + ".csv")) == 60
    assert not file_stem("a " * 100).endswith("_")
    assert file_stem("???", "data") == "data"


def test_downloaded_answers_are_named_after_their_question():
    from ui.tabs.ask_tab import answer_stem

    assert answer_stem("Total revenue by region") == "total_revenue_by_region"
    assert answer_stem("Unusual revenue values") != answer_stem("Total revenue by month")
    assert answer_stem("Your SQL") == answer_stem(None) == answer_stem("") == "veridash_answer"
