"""Data tab: searchable preview and the column profile table."""

from __future__ import annotations

import re
from datetime import UTC, datetime

import pandas as pd
import streamlit as st

from core.formatting import fmt_value, metric_kind, unit_label
from core.pipeline import Analysis
from core.profiler import ColType, ColumnProfile
from core.settings import HEAVY_VISUAL_ROW_LIMIT
from ui.components import esc, type_badge_html

PREVIEW_ROWS = 1_000


def _summary(col: ColumnProfile) -> str:
    s = col.stats
    if col.col_type == ColType.NUMBER and s:
        k = metric_kind(col.name, col.unit)
        return (
            f"mean {fmt_value(s['mean'], k)} · median {fmt_value(s['median'], k)} · "
            f"min {fmt_value(s['min'], k)} · max {fmt_value(s['max'], k)}"
        )
    if col.col_type == ColType.DATE and s:
        fmt = "%Y-%m-%d"
        return (
            f"{datetime.fromtimestamp(s['min'], tz=UTC).strftime(fmt)} to "
            f"{datetime.fromtimestamp(s['max'], tz=UTC).strftime(fmt)}"
        )
    if col.top_values:
        return ", ".join(f"{v} ({n:,})" for v, n in col.top_values[:3])
    return ""


def _completeness(missing_pct: float) -> str:
    """A small bar showing how complete a column is, with the share as text (and for screen readers)."""
    complete = max(0.0, 100.0 - missing_pct)
    tone = "ok" if missing_pct == 0 else "warn" if missing_pct < 5 else "bad"
    text = "100%" if missing_pct == 0 else f"{complete:.1f}%"
    return (f"<div class='vd-complete {tone}' title='{missing_pct:.1f}% missing'>"
            f"<span class='bar' aria-hidden='true'><span style='width:{complete:.1f}%'></span></span>"
            f"<span class='pct'>{text}</span></div>")


def profile_table_html(columns: list[ColumnProfile]) -> str:
    """The column profile as an escaped HTML table with type badges and completeness bars."""
    rows = []
    for c in columns:
        flags = []
        if c.mixed_type:
            flags.append("mixed types")
        if c.is_constant:
            flags.append("constant")
        if c.unit:
            flags.append(unit_label(c.unit))
        # The .lbl spans are shown only on phones, where each column becomes a stacked block
        # and the header row is hidden.
        rows.append(
            f"<tr><td class='name'><b>{esc(c.name)}</b></td><td class='type'>{type_badge_html(str(c.col_type))}</td>"
            f"<td class='complete'><span class='lbl'>Complete</span>{_completeness(c.missing_pct)}</td>"
            f"<td class='num'><span class='lbl'>Distinct values</span>{c.n_unique:,}</td>"
            f"<td class='wrap'>{esc(_summary(c))}</td><td class='notes'>{esc(', '.join(flags))}</td></tr>"
        )
    # The wrapper scrolls when a file has many columns, so it has to be reachable by keyboard.
    return (
        "<div class='vd-table-wrap' tabindex='0' role='region' aria-label='Column profile'>"
        "<table class='vd-table profile'><thead><tr><th>Column</th><th>Type</th>"
        "<th>Complete</th><th style='text-align:right'>Distinct</th>"
        f"<th>Summary</th><th>Notes</th></tr></thead><tbody>{''.join(rows)}</tbody></table></div>"
    )


def data_dictionary(columns: list[ColumnProfile]) -> pd.DataFrame:
    """One row per column: name, detected type, completeness and a short summary."""
    return pd.DataFrame(
        [
            {
                "column": c.name,
                "type": str(c.col_type),
                "unit": unit_label(c.unit),
                "missing_pct": round(c.missing_pct, 2),
                "distinct_values": c.n_unique,
                "summary": _summary(c),
                "notes": ", ".join(n for n, on in (("mixed types", c.mixed_type), ("constant", c.is_constant)) if on),
            }
            for c in columns
        ]
    )


def to_csv_bytes(df: pd.DataFrame, columns: list[ColumnProfile] | None = None) -> bytes:
    """CSV with ISO dates (no time part for date-only columns) and a BOM so Excel reads UTF-8."""
    out = df.copy()
    for col in columns or []:
        if col.col_type == ColType.DATE and col.name in out:
            fmt = "%Y-%m-%d %H:%M:%S" if col.stats.get("has_time") else "%Y-%m-%d"
            out[col.name] = out[col.name].dt.strftime(fmt)
    return out.to_csv(index=False).encode("utf-8-sig")


def _search(df: pd.DataFrame, term: str) -> pd.DataFrame:
    mask = pd.Series(False, index=df.index)
    lowered = term.lower()
    for col in df.columns:
        mask |= df[col].astype("string").str.lower().str.contains(lowered, regex=False, na=False)
    return df[mask]


def render(analysis: Analysis) -> None:
    """Render the preview and the profile."""
    profile = analysis.profile
    df = profile.df
    st.markdown("<p class='vd-chart-title' role='heading' aria-level='3'>Preview</p>", unsafe_allow_html=True)
    term = st.text_input("Search all columns", placeholder="Type to filter rows, for example a product or region",
                         key="vd_search", label_visibility="collapsed")
    view = df
    if len(df) > HEAVY_VISUAL_ROW_LIMIT:
        view = df.head(HEAVY_VISUAL_ROW_LIMIT)
        st.caption(f"Search covers the first {HEAVY_VISUAL_ROW_LIMIT:,} rows of {len(df):,}.")
    if term:
        view = _search(view, term)
    st.caption(f"Showing {min(len(view), PREVIEW_ROWS):,} of {len(view):,} matching rows (cleaned values).")
    date_only = {
        c.name: st.column_config.DatetimeColumn(format="YYYY-MM-DD")
        for c in profile.columns
        if c.col_type == ColType.DATE and not c.stats.get("has_time")
    }
    st.dataframe(view.head(PREVIEW_ROWS), hide_index=True, height=360, column_config=date_only)
    stem = re.sub(r"\.[A-Za-z0-9]+$", "", analysis.name) or "data"
    left, right, _ = st.columns([1, 1, 1.4], gap="small")
    with left:
        st.download_button(
            "Download matching rows" if term else "Download cleaned data",
            data=lambda: to_csv_bytes(view, profile.columns),
            file_name=f"{stem}_{'filtered' if term else 'cleaned'}.csv",
            mime="text/csv",
            width="stretch",
            on_click="ignore",
            key="dl_clean_csv",
        )
    with right:
        st.download_button(
            "Download data dictionary",
            data=lambda: to_csv_bytes(data_dictionary(profile.columns)),
            file_name=f"{stem}_data_dictionary.csv",
            mime="text/csv",
            width="stretch",
            on_click="ignore",
            key="dl_dictionary",
        )

    st.write("")
    st.markdown("<p class='vd-chart-title' role='heading' aria-level='3'>Column profile</p>", unsafe_allow_html=True)
    st.caption("Detected type, completeness and a short summary for every column. ID columns are excluded from charts.")
    st.markdown(profile_table_html(profile.columns), unsafe_allow_html=True)
