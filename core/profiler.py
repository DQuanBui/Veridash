"""Column type detection and per-column statistics.

The profiler turns a raw DataFrame into:

* a *typed* DataFrame (currency/percent strings parsed to numbers, dates to
  datetimes, yes/no to booleans) that every later step queries, and
* a :class:`Profile` with one :class:`ColumnProfile` per column.

Detected types: number, date, category, boolean, text and id.
"""

from __future__ import annotations

import re
import warnings
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from typing import Any

import numpy as np
import pandas as pd

from core.formatting import CURRENCY_SYMBOLS, currency_kind, currency_symbol, metric_kind


class ColType(StrEnum):
    """Semantic column types used throughout Veridash."""

    NUMBER = "number"
    DATE = "date"
    CATEGORY = "category"
    BOOLEAN = "boolean"
    TEXT = "text"
    ID = "id"


# A value must parse for at least this share of non-empty cells to adopt a type.
TYPE_THRESHOLD = 0.9
# Share at or above which a column that is not fully parseable counts as "mixed".
MIXED_FLOOR = 0.5
ID_UNIQUE_SHARE = 0.95
TEXT_AVG_LENGTH = 40
TOP_VALUES = 10

# What people type into a cell that has no value. Only used to decide whether the rest of a
# column is numbers or dates; in a text column these stay ordinary values.
PLACEHOLDERS = frozenset({
    "-", "--", "---", "–", "—", "?", ".", "n/a", "na", "n.a.", "#n/a", "nan", "null", "nil", "none",
    "tbd", "tba", "tbc", "missing", "unknown", "not available", "(blank)",
    "#div/0!", "#value!", "#ref!", "#name?", "#num!",
})
_TRUE = {"true", "yes", "y", "t", "1"}
_FALSE = {"false", "no", "n", "f", "0"}
_ID_NAME = re.compile(r"(?i)(^id$|[_\s\-.]id$|^id[_\s\-.]|_key$|^uuid$|_uuid$)|[a-z]ID$")
# The patterns below are plain strings, not compiled, and are written so that Python's re and
# Arrow's RE2 read them the same way. pandas hands a string pattern to Arrow, which matches a
# whole column at once; a compiled pattern is applied in Python one cell at a time, which made
# type detection take most of the time of loading a large file. RE2's \s is ASCII only, so the
# no-break spaces that some locales use as a thousands separator are listed by hand.
_SPACE = "\\s\u00a0\u2007\u2009\u202f"
_CURRENCY = rf"^[(\-+{_SPACE}]*[$€£¥]|[$€£¥][{_SPACE}]*\)?$"
_NUM_STRIP = rf"[$€£¥,%{_SPACE}()]"
# Everything around the digits and their separators: signs, currency, percent, brackets, spaces.
_NUM_WRAP = rf"[$€£¥%{_SPACE}()+\-]"
# The two ways of writing a number. "1,234" and "12" fit both; "12,5" and "1.234,56" only the
# second, "2.5" and "1,234.56" only the first.
_POINT_DECIMAL = r"^(?:\d+(?:\.\d+)?|\d{1,3}(?:,\d{3})+(?:\.\d+)?|\.\d+)$"
_COMMA_DECIMAL = r"^(?:\d+(?:,\d+)?|\d{1,3}(?:\.\d{3})+(?:,\d+)?|,\d+)$"
# Above this many values a column is first judged on a sample spread evenly over it.
SAMPLE_ABOVE = 10_000
SAMPLE_SIZE = 2_000
# A sample this far below the mixed-type floor cannot belong to a number column.
NOT_NUMERIC_BELOW = 0.25
# More distinct spellings than this cannot all be ways of writing yes and no.
MAX_BOOLEAN_SPELLINGS = 40
# A column is read with a decimal comma only when this share of its separated numbers can be
# nothing else, so a single typo cannot flip a column of thousands separators.
DECIMAL_COMMA_SHARE = 0.1
# A date written with numbers only, such as 13/06/2024, 5.6.24 or 05-06-2024 (but not 2024-06-05).
_NUMERIC_DATE = r"^(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{2,4})(?:\D|$)"
_IS_NUMERIC_DATE = _NUMERIC_DATE.replace(r"(\d", r"(?:\d")  # the same test, without capturing its parts


@dataclass
class ColumnProfile:
    """Profile of one column. ``stats`` keys depend on the column type."""

    name: str
    col_type: ColType
    raw_dtype: str
    n_missing: int
    missing_pct: float
    n_unique: int
    unique_pct: float
    is_constant: bool = False
    mixed_type: bool = False
    n_unparsed: int = 0
    unit: str | None = None
    decimal_comma: bool = False
    day_first: bool = False
    stats: dict[str, float] = field(default_factory=dict)
    top_values: list[tuple[str, int]] = field(default_factory=list)
    examples: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """Plain-dict form (JSON-serialisable)."""
        out = asdict(self)
        out["col_type"] = str(self.col_type)
        return out


@dataclass
class Profile:
    """Profile of a whole dataset."""

    df: pd.DataFrame
    columns: list[ColumnProfile]
    n_rows: int
    n_cols: int
    memory_bytes: int

    def get(self, name: str) -> ColumnProfile:
        """Return the profile of column ``name``."""
        for col in self.columns:
            if col.name == name:
                return col
        raise KeyError(name)

    def names(self, *types: ColType) -> list[str]:
        """Names of columns with any of the given types (all if none given)."""
        return [c.name for c in self.columns if not types or c.col_type in types]


def uses_decimal_comma(text: pd.Series) -> bool:
    """Whether a column of number strings is written the continental way, as in ``1.234,56``.

    ``1,234`` alone is ambiguous, so the column is judged as a whole: no value may need a
    decimal point (``2.5``, ``1,234.56``), and at least :data:`DECIMAL_COMMA_SHARE` of the
    values that contain a separator must only make sense with a decimal comma (``12,5``,
    ``0,75``, ``1.234,56``).
    """
    text = text.dropna()
    if not text.str.contains(r",|\..*\.", regex=True).any():
        return False  # no comma and no number with two dots (1.234.567): nothing to decide

    def judge(values: pd.Series) -> tuple[pd.Series, pd.Series]:
        body = values.str.replace(_NUM_WRAP, "", regex=True)
        body = body[body.str.contains(r"[.,]", regex=True)]
        return _matches(body, _POINT_DECIMAL), _matches(body, _COMMA_DECIMAL)

    if len(text) > SAMPLE_ABOVE:
        # One value that needs a decimal point settles it, and in an English-style file a
        # sample finds one at once. Only a column that passes goes on to be read in full.
        point, comma = judge(_spread(text))
        if (point & ~comma).any():
            return False
    point, comma = judge(text)
    if point.empty or (point & ~comma).any():
        return False
    return int((comma & ~point).sum()) >= max(1, DECIMAL_COMMA_SHARE * len(point))


def _matches(values: pd.Series, pattern: str) -> pd.Series:
    """Which values match ``pattern``, as plain booleans."""
    return values.str.contains(pattern, regex=True).fillna(False).astype(bool)


def _spread(values: pd.Series, size: int = SAMPLE_SIZE) -> pd.Series:
    """About ``size`` values taken at even steps, so every part of a long column is seen."""
    return values if len(values) <= size else values.iloc[:: len(values) // size]


def parse_numeric(series: pd.Series) -> tuple[pd.Series, float, str | None]:
    """Parse numbers stored as text, including currency, percent and accounting formats.

    Examples that parse: ``"$1,234.50"``, ``"(123)"`` (negative), ``"12.5%"``, ``" 7 "`` and,
    in a column written with a decimal comma, ``"1.234,56"``.

    Returns:
        ``(values, parse_ratio, unit)`` where ``values`` is float with NaN for
        unparseable cells, ``parse_ratio`` is the parseable share of non-empty
        cells and ``unit`` is ``"currency"`` (dollars), ``"currency:€"`` and the like for
        another symbol, ``"percent"`` or ``None``.
    """
    values, ratio, unit, _ = _parse_numeric(series)
    return values, ratio, unit


def _parse_numeric(series: pd.Series) -> tuple[pd.Series, float, str | None, bool]:
    """:func:`parse_numeric` plus whether the column was read with a decimal comma."""
    text = series.astype("string").str.strip()
    present = text.notna() & (text != "")
    nothing = pd.Series(np.nan, index=series.index, dtype="float64"), 0.0, None, False
    if not present.any():
        return nothing
    filled = text[present]
    if len(filled) > SAMPLE_ABOVE:
        # Names, notes and codes are most of a wide file. A sample shows they are not numbers,
        # which saves cleaning and converting every one of their cells. Dots go too, so that
        # 1.234.567,89 counts as a number here whichever way the column turns out to be written.
        sample = _spread(filled).str.replace(_NUM_STRIP, "", regex=True).str.replace(".", "", regex=False)
        if pd.to_numeric(sample, errors="coerce").notna().mean() < NOT_NUMERIC_BELOW:
            return nothing
    negative = _matches(text, r"^\(.*\)$")
    decimal_comma = uses_decimal_comma(filled)
    if decimal_comma:
        # Dots group thousands and the comma marks the decimals: 1.234,56 -> 1234.56
        text = text.str.replace(".", "", regex=False).str.replace(",", ".", regex=False)
        filled = text[present]
    cleaned = text.str.replace(_NUM_STRIP, "", regex=True)
    values = pd.to_numeric(cleaned, errors="coerce").astype("float64")
    values = values.where(~negative, -values)
    ratio = float(values[present].notna().mean())
    pct_share = float(filled.str.endswith("%").mean())
    cur_share = float(_matches(filled, _CURRENCY).mean())
    unit = "percent" if pct_share > 0.5 else None
    if unit is None and cur_share > 0.5:
        # Keep the symbol the file uses, so that euros and pounds are not shown as dollars.
        symbols = _spread(filled).str.extract(f"([{CURRENCY_SYMBOLS}])")[0].dropna()
        unit = currency_kind(symbols.mode().iloc[0] if len(symbols) else None)
    return values, ratio, unit, decimal_comma


def is_day_first(text: pd.Series) -> bool:
    """Whether numeric dates such as ``13/06/2024`` put the day before the month.

    ``05/06/2024`` alone could be 6 May or 5 June. The column settles it: day first when some
    first number is above 12 and no second number is. With no such value, or with both, the
    month-first reading is kept.
    """
    numeric = _matches(text, _IS_NUMERIC_DATE)
    if not numeric.any():
        return False  # ISO dates and month names: the common case, settled without taking dates apart
    parts = text[numeric].str.extract(_NUMERIC_DATE)
    first = pd.to_numeric(parts[0], errors="coerce")
    second = pd.to_numeric(parts[1], errors="coerce")
    return bool((first > 12).any() and not (second > 12).any())


def parse_dates(series: pd.Series) -> tuple[pd.Series | None, float]:
    """Parse date-like strings. Returns ``(datetimes, parse_ratio)`` or ``(None, 0)``."""
    parsed, ratio, _ = _parse_dates(series)
    return parsed, ratio


def _parse_dates(series: pd.Series) -> tuple[pd.Series | None, float, bool]:
    """:func:`parse_dates` plus whether the column was read day first."""
    text = series.astype("string").str.strip()
    present = text.dropna()
    present = present[present != ""]
    if present.empty:
        return None, 0.0, False
    sample = present.head(500)
    # Dates need a digit and some length; pure numbers are not dates.
    plausible = sample.str.contains(r"\d") & (sample.str.len() >= 6)
    if plausible.mean() < TYPE_THRESHOLD or sample.str.fullmatch(r"[-+]?\d+(\.\d+)?").mean() > 0.5:
        return None, 0.0, False
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        if pd.to_datetime(sample, errors="coerce", format="mixed").notna().mean() < MIXED_FLOOR:
            return None, 0.0, False
        parsed = pd.to_datetime(text, errors="coerce", format="mixed")
        day_first = is_day_first(present)
        if day_first:
            # Parsed one by one, 13/06 is read day first but 05/06 month first. Re-read the
            # numeric dates the same way; ISO dates (2024-06-05) must keep their own order.
            numeric = _matches(text, _IS_NUMERIC_DATE)
            parsed = parsed.where(
                ~numeric, pd.to_datetime(text.where(numeric), errors="coerce", format="mixed", dayfirst=True)
            )
    ratio = float(parsed[text.notna() & (text != "")].notna().mean())
    return parsed, ratio, day_first


def _as_boolean(series: pd.Series) -> pd.Series | None:
    """Return a nullable boolean Series if the column holds exactly two yes/no values."""
    if pd.api.types.is_bool_dtype(series):
        return series.astype("boolean")
    # Work on the distinct values: a column has a handful of them however many rows it has.
    spellings = series.dropna().unique()
    if not 0 < len(spellings) <= MAX_BOOLEAN_SPELLINGS:
        return None
    # Numeric 1.0 / 0.0 read from CSV should map too.
    token = {v: {"1.0": "1", "0.0": "0"}.get(t := str(v).strip().lower(), t) for v in spellings}
    uniq = set(token.values())
    if len(uniq) != 2 or not uniq <= (_TRUE | _FALSE) or not (uniq & _TRUE and uniq & _FALSE):
        return None
    return series.map({v: t in _TRUE for v, t in token.items()}).astype("boolean")


def _is_id_name(name: str) -> bool:
    return bool(_ID_NAME.search(name.strip()))


def _numeric_stats(values: pd.Series) -> dict[str, float]:
    v = values.dropna().astype("float64")
    if v.empty:
        return {}
    q1, median, q3 = (float(x) for x in np.percentile(v, [25, 50, 75]))
    iqr = q3 - q1
    if iqr > 0:
        lo, hi = q1 - 1.5 * iqr, q3 + 1.5 * iqr
        outliers = int(((v < lo) | (v > hi)).sum())
    else:
        lo = hi = median
        outliers = 0
    return {
        "count": float(len(v)),
        "sum": float(v.sum()),
        "mean": float(v.mean()),
        "median": median,
        "std": float(v.std(ddof=1)) if len(v) > 1 else 0.0,
        "min": float(v.min()),
        "max": float(v.max()),
        "p25": q1,
        "p75": q3,
        "iqr_low": lo,
        "iqr_high": hi,
        "outliers": float(outliers),
        "outlier_pct": 100.0 * outliers / len(v),
        "zeros": float((v == 0).sum()),
        "negatives": float((v < 0).sum()),
    }


def _date_stats(values: pd.Series) -> dict[str, float]:
    v = values.dropna()
    if v.empty:
        return {}
    return {
        "min": float(v.min().timestamp()),
        "max": float(v.max().timestamp()),
        "span_days": float((v.max() - v.min()).days),
        "has_time": float(bool((v.dt.normalize() != v).any())),
    }


def _top_values(series: pd.Series) -> list[tuple[str, int]]:
    counts = series.dropna().astype(str).value_counts().head(TOP_VALUES)
    return [(str(k), int(n)) for k, n in counts.items()]


def detect_column(name: str, series: pd.Series) -> tuple[ColType, pd.Series, dict[str, Any]]:
    """Detect the type of one column and return ``(type, typed_series, extras)``.

    ``extras`` may contain ``mixed_type``, ``n_unparsed``, ``unit``, ``decimal_comma`` and
    ``day_first``.
    """
    extras: dict[str, Any] = {}
    non_null = series.dropna()
    n_present = len(non_null)

    boolean = _as_boolean(series)
    if boolean is not None:
        return ColType.BOOLEAN, boolean, extras

    if pd.api.types.is_datetime64_any_dtype(series):
        typed = series
        if getattr(series.dt, "tz", None) is not None:
            typed = series.dt.tz_convert(None)
        return ColType.DATE, typed, extras

    if pd.api.types.is_numeric_dtype(series):
        typed = series
        unique_share = non_null.nunique() / n_present if n_present else 0
        is_integral = n_present and bool((non_null.astype("float64") % 1 == 0).all())
        if _is_id_name(name) and is_integral and unique_share >= ID_UNIQUE_SHARE:
            return ColType.ID, typed, extras
        return ColType.NUMBER, typed, extras

    # Text-like column: try numbers, then dates, then id/category/text.
    # A gap typed as "-" or "N/A" says nothing about what the other cells hold, so the type
    # is decided without those cells. They still count as values that could not be read.
    gaps = series.astype("string").str.strip().str.lower().isin(PLACEHOLDERS)
    has_gaps = bool(gaps.any())
    candidate = series.mask(gaps) if has_gaps else series

    values, num_ratio, unit, decimal_comma = _parse_numeric(candidate)
    if num_ratio >= TYPE_THRESHOLD:
        extras["unit"] = unit
        extras["decimal_comma"] = decimal_comma
        if num_ratio < 1.0 or has_gaps:
            extras["mixed_type"] = True
            extras["n_unparsed"] = int(values.isna().sum() - series.isna().sum())
        return ColType.NUMBER, values, extras
    if num_ratio >= MIXED_FLOOR:
        extras["mixed_type"] = True

    dates, date_ratio, day_first = _parse_dates(candidate)
    if dates is not None and date_ratio >= TYPE_THRESHOLD:
        extras["day_first"] = day_first
        if date_ratio < 1.0 or has_gaps:
            extras["mixed_type"] = True
            extras["n_unparsed"] = int(dates.isna().sum() - series.isna().sum())
        return ColType.DATE, dates, extras
    if dates is not None and date_ratio >= MIXED_FLOOR:
        extras["mixed_type"] = True

    text = series.astype("string").str.strip()
    text = text.mask(text == "")
    n_unique = text.nunique()
    unique_share = n_unique / n_present if n_present else 0
    if unique_share >= ID_UNIQUE_SHARE and n_present >= 20:
        no_spaces = not text.dropna().str.contains(r"\s").any()
        if _is_id_name(name) or (unique_share == 1.0 and no_spaces and text.dropna().str.contains(r"\d").all()):
            return ColType.ID, text, extras
    avg_len = float(text.dropna().str.len().mean()) if n_present else 0.0
    if avg_len > TEXT_AVG_LENGTH or (n_unique > 100 and unique_share > 0.5):
        return ColType.TEXT, text, extras
    return ColType.CATEGORY, text, extras


def _share_currency(columns: list[ColumnProfile]) -> None:
    """Give money columns that carry no symbol the one currency the rest of the file is written in.

    A file whose prices read ``€ 12,50`` is in euros, so its plain ``revenue`` column is too.
    Nothing is assumed when the file uses dollars, no symbol, or more than one currency.
    """
    symbols = {currency_symbol(c.unit) for c in columns} - {None}
    if len(symbols) != 1 or symbols == {"$"}:
        return
    kind = currency_kind(symbols.pop())
    for col in columns:
        if col.col_type == ColType.NUMBER and col.unit is None and metric_kind(col.name) == "currency":
            col.unit = kind


def profile_dataframe(df: pd.DataFrame) -> Profile:
    """Detect column types, build the typed DataFrame and compute statistics."""
    n_rows = len(df)
    typed: dict[str, pd.Series] = {}
    columns: list[ColumnProfile] = []
    for name in df.columns:
        raw = df[name]
        col_type, series, extras = detect_column(str(name), raw)
        typed[name] = series
        n_missing = int(series.isna().sum())
        n_unique = int(series.nunique(dropna=True))
        prof = ColumnProfile(
            name=str(name),
            col_type=col_type,
            raw_dtype=str(raw.dtype),
            n_missing=n_missing,
            missing_pct=100.0 * n_missing / n_rows if n_rows else 0.0,
            n_unique=n_unique,
            unique_pct=100.0 * n_unique / max(n_rows - n_missing, 1),
            is_constant=n_rows > 1 and n_unique <= 1,
            mixed_type=bool(extras.get("mixed_type", False)),
            n_unparsed=int(extras.get("n_unparsed", 0)),
            unit=extras.get("unit"),
            decimal_comma=bool(extras.get("decimal_comma", False)),
            day_first=bool(extras.get("day_first", False)),
            examples=[str(v) for v in raw.dropna().astype(str).unique()[:3]],
        )
        if col_type == ColType.NUMBER:
            prof.stats = _numeric_stats(series)
        elif col_type == ColType.DATE:
            prof.stats = _date_stats(series)
        if col_type in (ColType.CATEGORY, ColType.BOOLEAN, ColType.TEXT):
            prof.top_values = _top_values(series)
        columns.append(prof)

    _share_currency(columns)
    typed_df = pd.DataFrame(typed, index=df.index)
    return Profile(
        df=typed_df,
        columns=columns,
        n_rows=n_rows,
        n_cols=len(df.columns),
        memory_bytes=int(df.memory_usage(deep=True).sum()),
    )
