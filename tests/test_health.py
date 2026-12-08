"""Tests for core.health scoring and issue detection."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from core.health import FIX, HEALTH_WEIGHTS, assess_health, grade_for
from core.loader import load_file
from core.profiler import profile_dataframe


def _health(df: pd.DataFrame):
    return assess_health(profile_dataframe(df))


def test_clean_data_scores_100():
    df = pd.DataFrame({"a": np.arange(50, dtype=float), "b": ["x", "y"] * 25})
    report = _health(df)
    assert report.score == 100
    assert report.grade == "A"
    assert [i for i in report.issues if i.severity != "info"] == []


def test_missing_penalty_matches_formula():
    a = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, None, None]
    df = pd.DataFrame({"a": a, "b": list(range(10))})
    report = _health(df)
    # 2 of 20 cells missing = 10% -> 10 * 1.5 = 15 points
    check = next(c for c in report.checks if c.key == "missing_cells")
    assert check.measure == pytest.approx(10.0)
    assert check.penalty == pytest.approx(15.0)
    assert report.score == 85
    assert report.grade == "B"


def test_duplicates_detected():
    df = pd.DataFrame({"a": [1, 2, 3, 4, 1], "b": ["x", "y", "z", "w", "x"]})
    report = _health(df)
    assert report.duplicate_rows == 1
    assert any(i.check == "duplicate_rows" for i in report.issues)


def test_penalties_are_capped():
    df = pd.DataFrame({"a": [None] * 9 + [1.0], "b": [None] * 9 + ["x"]})
    check = next(c for c in _health(df).checks if c.key == "missing_cells")
    assert check.penalty == HEALTH_WEIGHTS["missing_cells"]["cap"]


def test_constant_mixed_and_outlier_issues():
    df = pd.DataFrame(
        {
            "currency": ["USD"] * 40,
            "price": [str(v) for v in range(1, 40)] + ["TBD"],
            "spiky": [1.0] * 30 + [2.0] * 7 + [500.0, 600.0, 700.0],
        }
    )
    checks = {i.check for i in _health(df).issues}
    assert {"constant_columns", "mixed_types", "outlier_columns"} <= checks


@pytest.mark.parametrize(("score", "grade"), [(100, "A"), (90, "A"), (89, "B"), (75, "C"), (60, "D"), (12, "F")])
def test_grades(score, grade):
    assert grade_for(score) == grade


def test_every_actionable_issue_has_a_fix():
    assert set(FIX) == set(HEALTH_WEIGHTS)
    data = b"id,amount,flag,note\n1,10,x,TBD\n1,10,x,TBD\n2,,x,ok\n3,1000000,x,5\n4,12,x,6\n5,11,x,7\n"
    report = assess_health(profile_dataframe(load_file(data, "f.csv").df))
    actionable = [i for i in report.issues if i.severity != "info"]
    assert actionable and all(i.fix for i in actionable)
    assert all(i.fix == "" for i in report.issues if i.check == "id_columns")


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        (["North", "north", "NORTH", "South"], [["North", "north", "NORTH"]]),
        (["New York", "New  York", "Paris"], [["New York", "New  York"]]),
        (["Straße", "STRASSE", "Rome"], [["Straße", "STRASSE"]]),  # casefold, not lower
        (["North", "South", "East"], []),
        (["A-1", "A 1", "A1"], []),  # punctuation is not spacing: these may be different codes
    ],
)
def test_label_variants(values, expected):
    from core.health import label_variants

    assert label_variants(pd.Series(values)) == expected


def test_label_variants_lists_the_commonest_spelling_first():
    from core.health import label_variants

    series = pd.Series(["north"] * 5 + ["North"] * 20 + ["east"] * 2 + ["East"] * 1 + ["West"] * 9)
    assert label_variants(series) == [["North", "north"], ["east", "East"]]


def test_inconsistent_labels_are_flagged_and_scored():
    """ "North" and "north" are one region counted as two; nothing reported that before."""
    df = pd.DataFrame({
        "region": ["North", "north", "South", "South", "East", "East"] * 10,
        "channel": ["Web", "web", "App", "app", "Store", "store"] * 10,
        "product": ["Lamp", "Desk", "Chair"] * 20,
        "sales": np.arange(60, dtype=float),
    })
    report = _health(df)
    check = next(c for c in report.checks if c.key == "label_variants")
    assert check.measure == 2 and check.penalty == pytest.approx(6.0)
    assert report.score == 94
    issue = next(i for i in report.issues if i.check == "label_variants")
    assert issue.title == "Inconsistent labels in 2 columns" and issue.severity == "medium"
    assert "region: North / north" in issue.detail and "channel: Web / web; App / app and 1 more" in issue.detail
    assert issue.columns == ["region", "channel"]
    assert "TRIM and PROPER" in issue.fix


def test_label_check_ignores_text_ids_and_clean_categories():
    df = pd.DataFrame({
        "note": [f"Customer said hello {i} times and then left without buying anything" for i in range(60)],
        "code": [f"AB{i:03d}" for i in range(30)] + [f"ab{i:03d}" for i in range(30)],  # an ID column
        "region": ["North", "South", "East"] * 20,
    })
    report = _health(df)
    assert next(c for c in report.checks if c.key == "label_variants").measure == 0
    assert not any(i.check == "label_variants" for i in report.issues)
