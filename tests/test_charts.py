"""Tests that every recommended chart renders to a Plotly figure."""

from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
import pytest

from core.engine import QueryEngine
from core.loader import load_file
from core.profiler import profile_dataframe
from core.recommender import make_selection, recommend_charts
from core.samples import EXAMPLES
from ui.charts import auto_figure, correlation_matrix, figure_for
from ui.theme import DARK, LIGHT


@pytest.mark.parametrize("tokens", [LIGHT, DARK], ids=["light", "dark"])
@pytest.mark.parametrize("key", list(EXAMPLES))
def test_figures_build_for_every_chart(key, tokens):
    ex = EXAMPLES[key]
    profile = profile_dataframe(load_file(ex.read_bytes(), ex.filename).df)
    with QueryEngine(profile.df) as engine:
        charts = recommend_charts(engine, profile, make_selection(profile))
    for chart in charts:
        fig = figure_for(chart, tokens)
        assert isinstance(fig, go.Figure)
        assert fig.layout.template is not None
        assert fig.data, chart.key
        if chart.kind == "heatmap":
            matrix = correlation_matrix(chart)
            assert (matrix.values == matrix.values.T).all()


def test_seasonality_is_drawn_as_upright_bars_in_calendar_order():
    ex = EXAMPLES["retail"]
    profile = profile_dataframe(load_file(ex.read_bytes(), ex.filename).df)
    with QueryEngine(profile.df) as engine:
        spec = next(c for c in recommend_charts(engine, profile, make_selection(profile)) if c.key == "seasonality")
    fig = figure_for(spec, LIGHT)
    bars = fig.data[0]
    assert isinstance(bars, go.Bar) and bars.orientation != "h"
    assert list(bars.x) == ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    assert bars.customdata[5][0] == "June"  # the full name is kept for the tooltip
    assert fig.layout.shapes[0].y0 == pytest.approx(spec.data["overall_average"].iloc[0])  # the average line
    label = fig.layout.annotations[0]
    assert label.text.startswith("Dotted line: average $")
    assert (label.yref, label.y) == ("paper", 1.04)  # above the plot, clear of the bars on a phone


def test_heatmap_never_prints_minus_zero():
    """The retail example has r = -0.004 between cost and discount; the cell must read 0.00."""
    import numpy as np

    ex = EXAMPLES["retail"]
    profile = profile_dataframe(load_file(ex.read_bytes(), ex.filename).df)
    with QueryEngine(profile.df) as engine:
        spec = next(c for c in recommend_charts(engine, profile, make_selection(profile)) if c.kind == "heatmap")
    assert (spec.data["r"].abs() < 0.005).any() and (spec.data["r"] < 0).any()  # the case exists in the data
    z = np.asarray(figure_for(spec, LIGHT).data[0].z, dtype=float)
    assert not np.signbit(z[z == 0]).any()
    assert np.allclose(z, np.round(correlation_matrix(spec).values, 2), equal_nan=True)
    assert not any(f.display == "-0.00" for f in spec.facts)


def test_auto_figure_choices():
    by_cat = pd.DataFrame({"region": ["A", "B", "C"], "total": [3, 2, 1]})
    assert isinstance(auto_figure(by_cat).data[0], go.Bar)
    by_date = pd.DataFrame({"d": pd.date_range("2024-01-01", periods=5), "v": range(5)})
    assert isinstance(auto_figure(by_date).data[0], go.Scatter)
    # Records that merely start with a date are not a series: no line is drawn through them.
    largest_orders = by_date.sort_values("v", ascending=False).assign(d=by_date["d"].sample(frac=1, random_state=3).values)
    assert not largest_orders["d"].is_monotonic_increasing
    assert auto_figure(largest_orders) is None
    same_day = pd.DataFrame({"d": pd.to_datetime(["2024-01-01", "2024-01-01", "2024-01-02"]), "v": [1, 9, 4]})
    assert auto_figure(same_day) is None
    assert auto_figure(pd.DataFrame({"only": [1, 2]})) is None
    assert auto_figure(pd.DataFrame({"a": ["x", "y"], "b": ["p", "q"]})) is None
