"""Tests for the DuckDB engine and the chart/KPI recommender."""

from __future__ import annotations

import pandas as pd
import pytest

from core.engine import QueryEngine, QueryError, quote_ident
from core.loader import load_file
from core.profiler import profile_dataframe
from core.recommender import (
    aggregation_for,
    build_kpis,
    is_measure,
    make_selection,
    pick_metric,
    recommend_charts,
)
from core.samples import EXAMPLES


@pytest.fixture(scope="module", params=list(EXAMPLES))
def analysed(request):
    ex = EXAMPLES[request.param]
    profile = profile_dataframe(load_file(ex.read_bytes(), ex.filename).df)
    sel = make_selection(profile)
    with QueryEngine(profile.df) as engine:
        kpis = build_kpis(engine, profile, sel)
        charts = recommend_charts(engine, profile, sel)
    return profile, sel, kpis, charts


def test_engine_blocks_file_access(tmp_path):
    path = tmp_path / "secret.csv"
    path.write_text("a\n1\n")
    with QueryEngine(pd.DataFrame({"a": [1]})) as engine:
        with pytest.raises(QueryError):
            engine.run(f"SELECT * FROM read_csv('{path.as_posix()}')")
        with pytest.raises(QueryError):
            engine.run("SET enable_external_access = true")


def test_engine_timeout():
    with QueryEngine(pd.DataFrame({"a": [1]})) as engine, pytest.raises(QueryError, match="longer than"):
        engine.run("SELECT COUNT(*) FROM range(100000000000) t(i) WHERE i % 7 = 3", timeout_s=0.2)


def test_engine_row_cap_and_quoting():
    df = pd.DataFrame({'weird "name"': range(50)})
    with QueryEngine(df) as engine:
        res = engine.run(f"SELECT {quote_ident(df.columns[0])} FROM data", max_rows=10)
    assert len(res.df) == 10 and res.truncated


def test_every_chart_sql_runs_and_returns_the_same_data(analysed):
    profile, _, _, charts = analysed
    assert 4 <= len(charts) <= 8
    with QueryEngine(profile.df) as engine:
        for chart in charts:
            fresh = engine.run(chart.sql).df
            assert not fresh.empty, chart.key
            assert fresh.shape == chart.data.shape, chart.key
            assert chart.insight, chart.key
            assert chart.facts, chart.key


def test_kpi_sql_runs(analysed):
    profile, _, kpis, _ = analysed
    assert 3 <= len(kpis) <= 4
    with QueryEngine(profile.df) as engine:
        for kpi in kpis:
            assert not engine.run(kpi.sql).df.empty, kpi.key


def test_ids_never_charted(analysed):
    profile, sel, _, charts = analysed
    ids = set(profile.names("id"))
    assert not ids & set(sel.numerics)
    for chart in charts:
        assert chart.x not in ids and chart.y not in ids


def test_retail_picks_revenue_and_monthly_trend():
    ex = EXAMPLES["retail"]
    profile = profile_dataframe(load_file(ex.read_bytes(), ex.filename).df)
    sel = make_selection(profile)
    assert (sel.metric, sel.agg, sel.date_col, sel.grain) == ("revenue", "SUM", "date", "month")
    assert pick_metric(profile, override="units") == "units"
    assert make_selection(profile, grain="quarter").grain == "quarter"


@pytest.mark.parametrize(
    "name",
    ["revenue", "units", "number_of_orders", "sales_per_day", "month_sales", "days_to_ship", "tenure_years",
     "hours_worked", "phone_calls", "long_term_debt", "yearly_income", "Unit Price", "discount_pct", "age"],
)
def test_measures_are_recognised(name):
    assert is_measure(name)


@pytest.mark.parametrize(
    "name",
    ["year", "fiscal_year", "FiscalYear", "Quarter", "month", "day_of_week", "ZipCode", "postal_code", "lat",
     "Longitude", "order_number", "invoice_no", "No.", "store_id", "StoreID", "price_code", "phone", "sku"],
)
def test_labels_stored_as_numbers_are_not_measures(name):
    assert not is_measure(name)


def _labelled(extra: dict | None = None) -> pd.DataFrame:
    n = 48
    frame = {
        "year": [2021, 2022, 2023, 2024] * 12,
        "zip": [10001 + (i * 37) % 900 for i in range(n)],
        "store_id": [i % 6 for i in range(n)],
        "team": list("abcd") * 12,
    }
    return pd.DataFrame({**frame, **(extra or {})})


def test_a_year_or_postcode_is_never_the_main_metric():
    """These came first in the file, so they used to win: "Total year" was 80,860."""
    profile = profile_dataframe(_labelled({"headcount": range(48), "bonus": [i * 1.5 for i in range(48)]}))
    sel = make_selection(profile)
    assert (sel.metric, sel.agg) == ("headcount", "SUM")
    assert sel.numerics == ["headcount", "bonus"]  # nothing is correlated with a postcode
    with QueryEngine(profile.df) as engine:
        titles = " | ".join(c.title for c in recommend_charts(engine, profile, sel))
    assert "zip" not in titles.lower() and "year" not in titles.lower() and "store" not in titles.lower()


def test_a_file_with_only_label_numbers_counts_records():
    profile = profile_dataframe(_labelled())
    sel = make_selection(profile)
    assert (sel.metric, sel.agg, sel.metric_label) == (None, "COUNT", "Records")
    with QueryEngine(profile.df) as engine:
        kpis = build_kpis(engine, profile, sel)
        charts = recommend_charts(engine, profile, sel)
    assert kpis[0].label == "Records" and kpis[0].value == 48
    assert charts and all("year" not in c.title.lower() for c in charts)


@pytest.mark.parametrize(
    "name",
    ["page_views", "usage_kwh", "messages_sent", "mileage", "storage_gb", "packages_shipped", "generated_leads",
     "operating_hours", "discount_amount", "net_revenue_after_discounts_usd", "total_price", "rating_count",
     "revenue", "units", "market_value", "TotalSales", "totalrevenue", "discountamount", "shares"],
)
def test_things_that_add_up_are_summed(name):
    """Most of these contain "age", "rate", "rating" or "discount" as letters and used to be averaged."""
    assert aggregation_for(name) == "SUM"


@pytest.mark.parametrize(
    "name",
    ["price", "unit_price", "unit_cost", "Unit Price", "unitprice", "discount", "discount_pct", "conversion_rate",
     "conversionrate", "avg_order_value", "revenue_per_user", "satisfaction", "performance_rating", "test_scores",
     "customerAge", "tenure", "salaries", "feedback_score"],
)
def test_levels_rates_and_scores_are_averaged(name):
    assert aggregation_for(name) == "AVG"


def test_a_metric_named_with_an_age_inside_is_totalled_end_to_end():
    df = pd.DataFrame({"channel": ["web", "app", "store"] * 20, "page_views": range(60), "feedback_score": [3, 4, 5] * 20})
    profile = profile_dataframe(df)
    sel = make_selection(profile, metric="page_views")
    assert (sel.agg, sel.metric_label, sel.metric_kind) == ("SUM", "Total page views", "number")
    score = make_selection(profile, metric="feedback_score")
    assert (score.agg, score.metric_kind) == ("AVG", "number")  # an average, and not in dollars
    with QueryEngine(profile.df) as engine:
        kpi = build_kpis(engine, profile, sel)[0]
    assert kpi.value == sum(range(60)) and kpi.display == "1,770"


def test_hints_rank_columns_by_word():
    """ "capacity" is not a city and "evaluation" is not a value."""
    df = pd.DataFrame({
        "capacity_band": ["low", "mid", "high"] * 20, "sales_region": ["n", "s", "e"] * 20,
        "evaluation_count": range(60), "order_amount": [i * 2.0 for i in range(60)],
    })
    sel = make_selection(profile_dataframe(df))
    assert sel.metric == "order_amount"
    assert sel.categories[0] == "sales_region"


def test_a_label_column_can_still_be_chosen_by_hand():
    profile = profile_dataframe(_labelled({"headcount": range(48)}))
    sel = make_selection(profile, metric="year")
    assert (sel.metric, sel.agg) == ("year", "AVG")  # an average year, never a total
    assert sel.numerics == ["year", "headcount"]


def _chart_for(df: pd.DataFrame, key: str, metric: str | None = None):
    profile = profile_dataframe(df)
    sel = make_selection(profile, metric=metric)
    with QueryEngine(profile.df) as engine:
        charts = recommend_charts(engine, profile, sel)
    return next((c for c in charts if c.key == key), None)


def _daily(days: int, start: str = "2024-01-01") -> pd.DataFrame:
    dates = pd.date_range(start, periods=days)
    # Sales rise through the week, and June is the best month.
    sales = [100.0 + 20 * d.day_of_week + (300 if d.month == 6 else 0) for d in dates]
    return pd.DataFrame({"date": dates.astype(str), "sales": sales, "store": ["ab"[i % 2] for i in range(days)]})


def test_trend_compares_the_last_month_with_the_same_month_a_year_earlier():
    spec = _chart_for(_daily(731, "2023-01-01"), "trend")  # 2023 and 2024 in full
    facts = {f.id: f.value for f in spec.facts}
    december = lambda year: sum(100.0 + 20 * d.day_of_week for d in pd.date_range(f"{year}-12-01", f"{year}-12-31"))  # noqa: E731
    assert facts["trend.last_period"] == "Dec 2024" and facts["trend.yoy_period"] == "Dec 2023"
    assert facts["trend.yoy_value"] == pytest.approx(december(2023))
    assert facts["trend.yoy_change_pct"] == pytest.approx(100 * (december(2024) - december(2023)) / december(2023))
    assert any(note.startswith("Dec 2024 against Dec 2023, a year earlier: ") for note in spec.notes)


@pytest.mark.parametrize(
    ("days", "start", "grain"),
    [
        (300, "2024-01-01", None),  # under a year of months: nothing to compare with
        (731, "2023-01-01", "week"),  # weeks do not line up from one year to the next
        (731, "2023-01-01", "day"),
    ],
    ids=["short", "weekly", "daily"],
)
def test_no_year_over_year_without_the_same_period_a_year_back(days, start, grain):
    profile = profile_dataframe(_daily(days, start))
    sel = make_selection(profile, grain=grain)
    with QueryEngine(profile.df) as engine:
        trend = next(c for c in recommend_charts(engine, profile, sel) if c.key == "trend")
    assert not any("yoy" in f.id for f in trend.facts)
    assert not any("a year earlier" in note for note in trend.notes)


def test_year_over_year_uses_the_last_complete_period_and_works_by_quarter():
    df = _daily(731 + 10, "2023-01-01")  # ten days into January 2025, which is left out
    monthly = {f.id: f.value for f in _chart_for(df, "trend").facts}
    assert (monthly["trend.last_period"], monthly["trend.yoy_period"]) == ("Dec 2024", "Dec 2023")
    profile = profile_dataframe(df)
    with QueryEngine(profile.df) as engine:
        charts = recommend_charts(engine, profile, make_selection(profile, grain="quarter"))
    quarterly = {f.id: f.value for f in next(c for c in charts if c.key == "trend").facts}
    assert (quarterly["trend.last_period"], quarterly["trend.yoy_period"]) == ("Q4 2024", "Q4 2023")


def test_year_over_year_finding_states_the_direction_and_passes_the_fact_check():
    from ai.factcheck import check_text, fact_check
    from core.pipeline import analyze, prepare

    ex = EXAMPLES["retail"]
    analysis = analyze(prepare(ex.read_bytes(), ex.filename))
    finding = next(s for s in analysis.rule_insights.findings if "a year earlier" in s.text)
    yoy = analysis.facts.by_id()["trend.yoy_change_pct"]
    assert f"is {'up' if yoy.value > 0 else 'down'} {yoy.display.lstrip('-')} on Dec 2023" in finding.text
    assert not fact_check([finding.text], analysis.facts).unverified
    # The same figure with the direction reversed must be caught.
    wrong = finding.text.replace(" is up ", " is down ") if yoy.value > 0 else finding.text.replace(" is down ", " is up ")
    assert not all(c.verified for c in check_text(wrong, analysis.facts))


def test_seasonality_by_month_needs_two_years_and_matches_pandas():
    df = _daily(731, "2023-01-01")  # 2023 and 2024 in full
    spec = _chart_for(df, "seasonality")
    assert spec is not None and spec.x == "month" and spec.meta["unit"] == "month"
    assert list(spec.data["month"])[:3] == ["January", "February", "March"] and len(spec.data) == 12
    assert set(spec.data["months_averaged"]) == {2}

    monthly = df.assign(date=pd.to_datetime(df["date"])).set_index("date")["sales"].resample("MS").sum()
    expected = monthly.groupby(monthly.index.month_name()).mean()
    for row in spec.data.itertuples(index=False):
        assert row.typical_total_sales == pytest.approx(expected[row.month])
    assert spec.data["overall_average"].iloc[0] == pytest.approx(expected.mean())
    assert spec.data["month"].iloc[spec.meta["peak"] - 1] == "June"
    assert "June is the strongest month" in spec.insight
    assert any("Based on 2 years" in note for note in spec.notes)


def test_seasonality_leaves_out_a_month_that_is_still_running():
    df = _daily(731 + 10, "2023-01-01")  # ten days into January 2025
    spec = _chart_for(df, "seasonality")
    january = spec.data.set_index("month").loc["January"]
    assert january["months_averaged"] == 2  # not three: the partial month would drag the average down
    full_januaries = [sum(100.0 + 20 * d.day_of_week for d in pd.date_range(f"{y}-01-01", f"{y}-01-31")) for y in (2023, 2024)]
    assert january["typical_total_sales"] == pytest.approx(sum(full_januaries) / 2)


def test_seasonality_falls_back_to_weekdays_for_a_shorter_file():
    spec = _chart_for(_daily(120), "seasonality")
    assert spec is not None and spec.x == "weekday" and spec.title == "Total sales in a typical week, by weekday"
    assert list(spec.data["weekday"]) == ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    assert spec.data["weekday"].iloc[spec.meta["peak"] - 1] == "Sunday"
    assert spec.data["weekday"].iloc[spec.meta["low"] - 1] == "Monday"
    assert spec.data["days_averaged"].min() >= 17


@pytest.mark.parametrize(
    ("frame", "metric"),
    [
        (_daily(20), None),  # under four weeks: each weekday seen fewer than four times
        (_daily(120).drop(columns="date"), None),  # no date
        (_daily(120).rename(columns={"sales": "satisfaction_score"}), "satisfaction_score"),  # an average
        (_daily(120).assign(sales=5.0), None),  # no variation, nothing to show
    ],
    ids=["too-short", "no-date", "average-metric", "flat"],
)
def test_seasonality_is_skipped_when_it_would_mislead(frame, metric):
    assert _chart_for(frame, "seasonality", metric) is None


def test_seasonality_text_passes_the_fact_check_and_keeps_groups_honest():
    from ai.factcheck import check_text, fact_check
    from core.pipeline import analyze, prepare

    ex = EXAMPLES["retail"]
    analysis = analyze(prepare(ex.read_bytes(), ex.filename))
    spec = next(c for c in analysis.charts if c.key == "seasonality")
    finding = next(s for s in analysis.rule_insights.findings if "typical year" in s.text)
    rec = next(r for r in analysis.rule_insights.recommendations if "repeating pattern" in r.hypothesis)
    report = fact_check([spec.insight, finding.text, rec.evidence], analysis.facts)
    assert report.total >= 6 and not report.unverified
    assert set(finding.fact_ids) <= set(analysis.facts.by_id())

    # June's figure next to another month's name must still be caught.
    june = analysis.facts.by_id()[f"seasonality.{spec.meta['peak']}.value"].display
    claims = check_text(f"August comes to {june}.", analysis.facts)
    assert [c.verified for c in claims] == [False]


def test_total_matches_pandas():
    ex = EXAMPLES["retail"]
    profile = profile_dataframe(load_file(ex.read_bytes(), ex.filename).df)
    sel = make_selection(profile)
    with QueryEngine(profile.df) as engine:
        kpis = {k.key: k for k in build_kpis(engine, profile, sel)}
    assert kpis["metric"].value == pytest.approx(profile.df["revenue"].sum())
    assert kpis["records"].value == len(profile.df)


def _drivers_for(df: pd.DataFrame, metric: str | None = None, grain: str = "month"):
    profile = profile_dataframe(df)
    sel = make_selection(profile, metric=metric, grain=grain)
    with QueryEngine(profile.df) as engine:
        charts = recommend_charts(engine, profile, sel)
    return sel, next((c for c in charts if c.key == "drivers"), None)


def _monthly_sales() -> pd.DataFrame:
    rows = []
    for month, amounts in {"2024-01-15": (100, 50, 30), "2024-02-15": (160, 20, 30), "2024-03-15": (200, 10, 45)}.items():
        for region, amount in zip(("East", "West", "North"), amounts, strict=True):
            rows.append({"date": month, "region": region, "revenue": float(amount)})
    rows.append({"date": "2024-03-31", "region": "East", "revenue": 0.0})  # keeps March complete
    return pd.DataFrame(rows)


def test_drivers_add_up_to_the_total_change():
    _, spec = _drivers_for(_monthly_sales())
    assert spec is not None and spec.kind == "bar" and spec.meta["diverging"]
    facts = {f.id: f.value for f in spec.facts}
    assert facts["drivers.last_period"] == "Mar 2024" and facts["drivers.prev_period"] == "Feb 2024"
    assert facts["drivers.total_change"] == pytest.approx(255 - 210)
    assert spec.data["change"].sum() == pytest.approx(facts["drivers.total_change"])
    # Largest mover first, and decreases are kept with their sign.
    assert list(spec.data["region"]) == ["East", "North", "West"]
    assert facts["drivers.3.change"] == pytest.approx(-10)
    assert "East moved the most (+$40)" in spec.insight
    assert "West pulled the other way (-$10)" in spec.insight


def test_drivers_skip_averages_and_files_without_dates():
    df = _monthly_sales().rename(columns={"revenue": "satisfaction_score"})
    sel, spec = _drivers_for(df, metric="satisfaction_score")
    assert sel.agg == "AVG" and spec is None
    _, spec = _drivers_for(_monthly_sales().drop(columns="date"))
    assert spec is None


def test_drivers_text_passes_the_fact_check():
    from ai.factcheck import fact_check
    from core.pipeline import analyze, prepare

    ex = EXAMPLES["retail"]
    analysis = analyze(prepare(ex.read_bytes(), ex.filename))
    spec = next(c for c in analysis.charts if c.key == "drivers")
    texts = [spec.insight, *[s.text for s in analysis.rule_insights.findings if "changed by" in s.text]]
    assert len(texts) == 2
    report = fact_check(texts, analysis.facts)
    assert report.total and not report.unverified
