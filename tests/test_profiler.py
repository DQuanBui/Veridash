"""Tests for core.profiler type detection and statistics."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from core.pipeline import prepare
from core.profiler import (
    ColType,
    is_day_first,
    parse_numeric,
    profile_dataframe,
    uses_decimal_comma,
)


def _types(df: pd.DataFrame) -> dict[str, ColType]:
    return {c.name: c.col_type for c in profile_dataframe(df).columns}


def test_detects_core_types():
    n = 60
    df = pd.DataFrame(
        {
            "order_id": range(1, n + 1),
            "date": pd.date_range("2024-01-01", periods=n).astype(str),
            "region": ["North", "South", "East"] * 20,
            "revenue": np.linspace(10, 600, n),
            "returned": ["Yes", "No"] * 30,
            "notes": [f"Customer comment number {i} describing the order in detail" for i in range(n)],
        }
    )
    assert _types(df) == {
        "order_id": ColType.ID,
        "date": ColType.DATE,
        "region": ColType.CATEGORY,
        "revenue": ColType.NUMBER,
        "returned": ColType.BOOLEAN,
        "notes": ColType.TEXT,
    }


@pytest.mark.parametrize(
    ("raw", "expected", "unit"),
    [
        (["$1,234.50", "$10", "$0.99"], [1234.5, 10.0, 0.99], "currency"),
        (["(123)", "45", "-6"], [-123.0, 45.0, -6.0], None),
        (["12.5%", "50%", "0%"], [12.5, 50.0, 0.0], "percent"),
        (["€1,000", "€ 2", "€3"], [1000.0, 2.0, 3.0], "currency:€"),
        (["£12.50", "£1,000", "(£3)"], [12.5, 1000.0, -3.0], "currency:£"),
        (["¥120,000", "¥5", "¥80"], [120000.0, 5.0, 80.0], "currency:¥"),
    ],
)
def test_parse_numeric_formats(raw, expected, unit):
    values, ratio, got_unit = parse_numeric(pd.Series(raw))
    assert ratio == 1.0
    assert values.tolist() == pytest.approx(expected)
    assert got_unit == unit


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (["12,5", "7,25", "100"], [12.5, 7.25, 100.0]),
        (["1.234,56", "12,00", "0,5"], [1234.56, 12.0, 0.5]),
        (["€ 1.250,00", "€ 99,90", "(€ 3,50)"], [1250.0, 99.9, -3.5]),
        (["12,5%", "-0,75%", "3%"], [12.5, -0.75, 3.0]),
        (["1.234.567", "2,5", "10"], [1234567.0, 2.5, 10.0]),
    ],
)
def test_decimal_comma_numbers(raw, expected):
    values, ratio, _ = parse_numeric(pd.Series(raw))
    assert ratio == 1.0
    assert values.tolist() == pytest.approx(expected)
    assert uses_decimal_comma(pd.Series(raw, dtype="string"))


@pytest.mark.parametrize(
    "raw",
    [
        ["1,234", "5,678", "12"],  # could be either; thousands is the long-standing reading
        ["1,234.56", "12,5", "3"],  # a decimal point settles it
        ["2.5", "12,5"],  # both conventions in one column
        ["1,234"] * 30 + ["1,5"],  # one typo must not turn thousands into decimals
        ["12", "7", "100"],
    ],
)
def test_thousands_commas_are_not_decimal_commas(raw):
    assert not uses_decimal_comma(pd.Series(raw, dtype="string"))


def test_decimal_comma_column_is_flagged_and_explained():
    rows = "\n".join(f"item {i};{i},50;{i}" for i in range(1, 31))
    prepared = prepare(f"name;price;qty\n{rows}".encode(), "prices.csv")
    price = prepared.profile.get("price")
    assert price.col_type == ColType.NUMBER
    assert price.decimal_comma
    assert not prepared.profile.get("qty").decimal_comma
    assert prepared.profile.df["price"].sum() == pytest.approx(sum(i + 0.5 for i in range(1, 31)))
    assert any("price uses a decimal comma" in note for note in prepared.loaded.notes)


def test_day_first_dates_are_read_the_same_way_in_every_row():
    """13/06 can only be 13 June, so 05/06 in the same column is 5 June, not 6 May."""
    days = ["05/06/2024", "13/06/2024", "25/06/2024", "01/07/2024", "12/07/2024"] * 6
    prof = profile_dataframe(pd.DataFrame({"order_date": days, "v": range(30)}))
    col = prof.get("order_date")
    assert col.col_type == ColType.DATE
    assert col.day_first
    assert prof.df["order_date"].head(5).dt.strftime("%Y-%m-%d").tolist() == [
        "2024-06-05", "2024-06-13", "2024-06-25", "2024-07-01", "2024-07-12",
    ]
    assert prof.df["order_date"].max() == pd.Timestamp("2024-07-12")


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        (["05/06/2024", "06/13/2024", "06/25/2024"], False),  # month first: 13 and 25 are days
        (["05/06/2024", "07/08/2024", "01/02/2024"], False),  # nothing above 12, keep month first
        (["13/06/2024", "06/13/2024"], False),  # contradictory
        (["2024-06-13", "2024-06-05"], False),  # ISO dates are never day first
        (["13.06.2024", "5.6.24"], True),
        (["13-06-2024 14:30", "05-06-2024 09:00"], True),
    ],
)
def test_is_day_first(values, expected):
    assert is_day_first(pd.Series(values, dtype="string")) is expected


def test_iso_dates_in_a_day_first_column_keep_their_order():
    days = ["13/06/2024", "05/06/2024", "2024-06-05", "25/06/2024"] * 6
    parsed = profile_dataframe(pd.DataFrame({"d": days})).df["d"]
    assert parsed.head(4).dt.strftime("%Y-%m-%d").tolist() == ["2024-06-13", "2024-06-05", "2024-06-05", "2024-06-25"]


def test_month_first_dates_are_unchanged_and_not_flagged():
    days = ["06/05/2024", "06/13/2024", "06/25/2024"] * 8
    prof = profile_dataframe(pd.DataFrame({"d": days}))
    assert not prof.get("d").day_first
    assert prof.df["d"].iloc[0] == pd.Timestamp("2024-06-05")


def test_day_first_note_is_shown_under_the_file_name():
    rows = "\n".join(f"{day:02d}/03/2024,{day}" for day in range(1, 29))
    prepared = prepare(f"sold_on,units\n{rows}".encode(), "march.csv")
    assert any("sold_on is written day first" in note for note in prepared.loaded.notes)
    assert prepared.profile.get("sold_on").stats["span_days"] == 27


def test_a_file_in_euros_is_shown_in_euros():
    """The price column says the file is in euros, so the plain revenue column is in euros too."""
    rows = "\n".join(f"item {i};€ {i},50;{i * 100};{i}" for i in range(1, 31))
    prepared = prepare(f"name;price;revenue;units\n{rows}".encode(), "preise.csv")
    units = {c.name: c.unit for c in prepared.profile.columns}
    assert units == {"name": None, "price": "currency:€", "revenue": "currency:€", "units": None}


@pytest.mark.parametrize(
    ("header", "row", "expected"),
    [
        ("price,revenue", '"$5","100"', {"price": "currency", "revenue": None}),  # dollars are the default already
        ("price,fee,revenue", '"€5","£2","100"', {"price": "currency:€", "fee": "currency:£", "revenue": None}),
        ("price,headcount", '"€5","100"', {"price": "currency:€", "headcount": None}),  # not money by its name
        ("revenue,units", '"100","3"', {"revenue": None, "units": None}),  # no symbol anywhere: nothing assumed
    ],
    ids=["dollars", "two-currencies", "not-money", "no-symbols"],
)
def test_the_file_currency_is_only_shared_when_it_is_certain(header, row, expected):
    data = (header + "\n" + "\n".join([row] * 25)).encode()
    assert {c.name: c.unit for c in prepare(data, "x.csv").profile.columns} == expected


def test_currency_strings_become_numbers_in_typed_frame():
    prof = profile_dataframe(pd.DataFrame({"price": ["$1,000", "$2,500", "($300)"] * 5}))
    col = prof.get("price")
    assert col.col_type == ColType.NUMBER
    assert col.unit == "currency"
    assert prof.df["price"].sum() == pytest.approx((1000 + 2500 - 300) * 5)


def test_mixed_type_column_flagged():
    values = [str(v) for v in range(1, 40)] + ["TBD"]
    col = profile_dataframe(pd.DataFrame({"unit_price": values})).get("unit_price")
    assert col.col_type == ColType.NUMBER
    assert col.mixed_type
    assert col.n_unparsed == 1


@pytest.mark.parametrize("gap", ["-", "N/A", "—", "#DIV/0!", "unknown"])
def test_a_number_column_with_many_typed_gaps_stays_a_number(gap):
    """One cell in eight holds a placeholder: under the 90% bar, but the rest are all numbers."""
    values = [gap if i % 8 == 0 else str(i * 10) for i in range(40)]
    col = profile_dataframe(pd.DataFrame({"units": values})).get("units")
    assert col.col_type == ColType.NUMBER
    assert col.mixed_type  # still reported, with the count, so the gaps are not hidden
    assert col.n_unparsed == 5
    assert col.n_missing == 5
    assert col.stats["sum"] == sum(i * 10 for i in range(40) if i % 8)


def test_a_date_column_with_typed_gaps_stays_a_date():
    days = ["TBD" if i % 6 == 0 else f"2024-03-{i % 28 + 1:02d}" for i in range(36)]
    col = profile_dataframe(pd.DataFrame({"shipped": days})).get("shipped")
    assert col.col_type == ColType.DATE
    assert col.mixed_type
    assert col.n_unparsed == 6


def test_placeholders_do_not_turn_text_into_numbers():
    codes = ["-", "N/A", "A1", "B2", "C3", "-"] * 6
    col = profile_dataframe(pd.DataFrame({"code": codes})).get("code")
    assert col.col_type == ColType.CATEGORY
    assert ("-", 12) in col.top_values  # in a text column a dash is still a value

    words = ["12", "abc", "def", "ghi", "-", "jkl"] * 6
    assert profile_dataframe(pd.DataFrame({"w": words})).get("w").col_type == ColType.CATEGORY


LONG = 25_000  # above the size at which a column is first judged on a sample


@pytest.mark.parametrize(
    ("values", "expected_type", "expected_sum"),
    [
        (["$1,234.50", "$10", "($300)"], ColType.NUMBER, 1234.5 + 10 - 300),
        (["1.234.567,89", "2.345.678,10", "999.999,99"], ColType.NUMBER, 1234567.89 + 2345678.10 + 999999.99),
        (["1.234.567", "2.345.678", "12"], ColType.NUMBER, 1234567 + 2345678 + 12),
        (["1 234,56", "2 345,10", "12,00"], ColType.NUMBER, 1234.56 + 2345.10 + 12),  # no-break spaces
        (["North", "South", "East"], ColType.CATEGORY, None),
        (["192.168.1.1", "10.0.0.2", "172.16.0.9"], ColType.CATEGORY, None),
    ],
    ids=["currency", "decimal-comma-millions", "dots-only", "no-break-spaces", "words", "ip-addresses"],
)
def test_long_columns_are_typed_like_short_ones(values, expected_type, expected_sum):
    """Sampling a long column first must never change what it is read as."""
    for n in (30, LONG):
        prof = profile_dataframe(pd.DataFrame({"c": [values[i % 3] for i in range(n)]}))
        assert prof.get("c").col_type == expected_type, n
        if expected_sum is not None:
            assert prof.df["c"].head(3).sum() == pytest.approx(expected_sum), n


def test_one_late_decimal_point_still_rules_out_a_decimal_comma():
    """The sample only ever proves a column is not decimal-comma; a yes is confirmed on every value."""
    late = pd.Series(["12,5"] * (LONG - 1) + ["2.5"], dtype="string")
    assert not uses_decimal_comma(late)
    assert uses_decimal_comma(pd.Series(["12,5"] * LONG, dtype="string"))


def test_a_long_text_column_with_a_few_numbers_stays_text():
    values = [f"Customer {i}" for i in range(LONG - 3)] + ["1", "2", "3"]
    col = profile_dataframe(pd.DataFrame({"name": values})).get("name")
    assert col.col_type in (ColType.TEXT, ColType.ID)
    assert not col.mixed_type


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        (["Yes", "no", "YES ", " No", None], [True, False, True, False, pd.NA]),
        ([1, 0, 1.0, 0.0], [True, False, True, False]),
        (["1", "0", "1.0", "0.0"], [True, False, True, False]),
        (["T", "F", "t"], [True, False, True]),
    ],
)
def test_yes_no_spellings_become_booleans(values, expected):
    typed = profile_dataframe(pd.DataFrame({"flag": values * 5})).df["flag"]
    assert str(typed.dtype) == "boolean"
    assert typed.head(len(expected)).tolist() == expected


@pytest.mark.parametrize("values", [["Yes", "No", "Maybe"], ["Yes", "Yes"], [f"v{i}" for i in range(60)]])
def test_other_columns_are_not_booleans(values):
    assert _types(pd.DataFrame({"c": values * 2}))["c"] != ColType.BOOLEAN


def test_patterns_stay_plain_strings_so_arrow_can_run_them():
    """A compiled pattern makes pandas fall back to Python, one cell at a time."""
    from core import profiler

    for name in ("_CURRENCY", "_NUM_STRIP", "_NUM_WRAP", "_POINT_DECIMAL", "_COMMA_DECIMAL", "_NUMERIC_DATE", "_IS_NUMERIC_DATE"):
        pattern = getattr(profiler, name)
        assert isinstance(pattern, str), name
        assert "(?!" not in pattern and "(?<" not in pattern, name  # RE2 has no lookaround


def test_numeric_id_needs_uniqueness():
    df = pd.DataFrame({"store_id": [1, 2, 3, 1, 2, 3] * 10, "customer_id": range(60)})
    types = _types(df)
    assert types["store_id"] == ColType.NUMBER
    assert types["customer_id"] == ColType.ID


def test_constant_and_missing_stats():
    df = pd.DataFrame({"currency": ["USD"] * 10, "x": [1.0, None, 3.0, None, 5.0, 6, 7, 8, 9, 10]})
    prof = profile_dataframe(df)
    assert prof.get("currency").is_constant
    x = prof.get("x")
    assert x.n_missing == 2
    assert x.missing_pct == pytest.approx(20.0)
    assert x.stats["sum"] == pytest.approx(49.0)


def test_iqr_outliers():
    values = [10.0] * 5 + [11.0] * 5 + [12.0] * 5 + [1000.0]
    col = profile_dataframe(pd.DataFrame({"v": values})).get("v")
    assert col.stats["outliers"] == 1
    assert col.stats["outlier_pct"] == pytest.approx(100 / 16)


def test_weekday_names_are_not_dates():
    assert _types(pd.DataFrame({"day": ["Mon", "Tue", "Wed"] * 10}))["day"] == ColType.CATEGORY
