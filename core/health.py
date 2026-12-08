"""Data health score: a transparent 0-100 score with an itemised issues list.

Formula::

    score = 100 - sum(min(cap_i, points_per_unit_i * measure_i))

Each check's weight and cap live in :data:`HEALTH_WEIGHTS`, which the Guide
page renders directly so the documentation can never drift from the code.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from core.formatting import plural
from core.profiler import ColType, Profile

HEALTH_WEIGHTS: dict[str, dict[str, Any]] = {
    "missing_cells": {
        "label": "Missing cells",
        "unit": "% of all cells",
        "points_per_unit": 1.5,
        "cap": 30,
    },
    "duplicate_rows": {
        "label": "Duplicate rows",
        "unit": "% of rows",
        "points_per_unit": 2.0,
        "cap": 20,
    },
    "mixed_types": {
        "label": "Mixed-type columns",
        "unit": "columns",
        "points_per_unit": 5.0,
        "cap": 20,
    },
    "constant_columns": {
        "label": "Constant columns",
        "unit": "columns",
        "points_per_unit": 3.0,
        "cap": 10,
    },
    "outlier_columns": {
        "label": "High-outlier columns",
        "unit": "numeric columns with more than 5% IQR outliers",
        "points_per_unit": 3.0,
        "cap": 15,
    },
    "label_variants": {
        "label": "Inconsistent labels",
        "unit": "category columns where a label is spelled more than one way",
        "points_per_unit": 3.0,
        "cap": 12,
    },
}
OUTLIER_SHARE_THRESHOLD = 5.0  # percent of a column's values outside 1.5 x IQR
GRADE_BANDS: list[tuple[int, str]] = [(90, "A"), (80, "B"), (70, "C"), (60, "D"), (0, "F")]

WHY = {
    "missing_cells": "Missing values shrink the sample behind every total and average, "
    "and can bias results when they are not random.",
    "duplicate_rows": "Duplicate rows count the same record twice, inflating totals and counts.",
    "mixed_types": "Values that are not numbers are left out of sums and averages, "
    "so totals for these columns may be understated.",
    "constant_columns": "A column with a single value carries no information for analysis.",
    "outlier_columns": "A few extreme values can dominate averages and stretch chart axes. "
    "Check whether they are errors or real events.",
    "label_variants": "The same group written two ways, such as North and north, is counted as two groups, "
    "so its total is split and rankings can change.",
    "id_columns": "Identifier columns are unique per row, so charting them is meaningless.",
}

# A practical next step for each issue, in plain language with Excel and Power Query pointers.
FIX = {
    "missing_cells": "Fill gaps at the source if you can. Otherwise choose per column: leave them blank "
    "(Veridash skips them), fill a default such as 0 or Unknown, or drop the rows. In Excel, Go To Special > "
    "Blanks selects every empty cell.",
    "duplicate_rows": "First check whether the copies are real, such as two identical orders, or an export "
    "error. To remove them: Excel Data > Remove Duplicates, or Power Query Remove Rows > Remove Duplicates.",
    "mixed_types": "Replace placeholder text such as N/A, TBD or a dash with an empty cell, keep units in the "
    "header instead of the cells, then upload again.",
    "constant_columns": "Usually safe to delete. Keep the column only if it documents the file, such as a "
    "currency or a country.",
    "outlier_columns": "Under Ask your data, the Unusual values question lists these records for the main metric; "
    "for another column, sort it on the Data tab. Correct typos at the source, keep genuine large values and "
    "read the median alongside the average.",
    "label_variants": "Pick one spelling for each label and use it everywhere. In Excel, TRIM and PROPER tidy "
    "spacing and capitals, or use Find and Replace; in Power Query, Transform > Format > Trim and Capitalize "
    "Each Word. Then upload the file again.",
}


@dataclass
class CheckResult:
    """Outcome of one weighted health check."""

    key: str
    label: str
    measure: float
    points_per_unit: float
    cap: float
    penalty: float


@dataclass
class Issue:
    """A user-facing data issue with a severity and a "why it matters" line."""

    severity: str  # high | medium | low | info
    title: str
    detail: str
    why: str
    check: str
    columns: list[str] = field(default_factory=list)

    @property
    def fix(self) -> str:
        """A practical next step, or an empty string when nothing needs fixing."""
        return FIX.get(self.check, "")


@dataclass
class HealthReport:
    """Overall score, grade, per-check penalties and issues."""

    score: int
    grade: str
    checks: list[CheckResult]
    issues: list[Issue]
    missing_cells: int
    total_cells: int
    duplicate_rows: int

    @property
    def missing_pct(self) -> float:
        """Missing cells as a percent of all cells."""
        return 100.0 * self.missing_cells / self.total_cells if self.total_cells else 0.0


def grade_for(score: float) -> str:
    """Map a 0-100 score to a letter grade A-F."""
    for floor, letter in GRADE_BANDS:
        if score >= floor:
            return letter
    return "F"


def _severity(penalty: float) -> str:
    if penalty >= 10:
        return "high"
    if penalty >= 4:
        return "medium"
    return "low"


def _fmt_cols(items: list[tuple[str, float]], suffix: str = "%") -> str:
    shown = ", ".join(f"{name} ({value:.1f}{suffix})" for name, value in items[:5])
    more = f" and {len(items) - 5} more" if len(items) > 5 else ""
    return shown + more


def label_variants(series: pd.Series) -> list[list[str]]:
    """Labels of a category column that are spelled more than one way.

    Two spellings are the same label when they differ only by capital letters or by spacing
    (``North``, ``north``, ``NORTH`` and ``New  York`` / ``New York``). Returns one list per
    such label, most frequent spelling first, and the labels with the most rows first.
    """
    counts = series.dropna().astype(str).value_counts()
    groups: dict[str, list[str]] = {}
    for spelling in counts.index:
        groups.setdefault(" ".join(spelling.split()).casefold(), []).append(spelling)
    return [spellings for spellings in groups.values() if len(spellings) > 1]


def assess_health(profile: Profile) -> HealthReport:
    """Compute the health score and issues for a profiled dataset."""
    df = profile.df
    total_cells = profile.n_rows * profile.n_cols
    missing_cells = int(sum(c.n_missing for c in profile.columns))
    duplicate_rows = int(df.duplicated().sum()) if profile.n_rows else 0

    mixed = [c for c in profile.columns if c.mixed_type]
    constant = [c for c in profile.columns if c.is_constant]
    outlier_cols = [
        c
        for c in profile.columns
        if c.col_type == ColType.NUMBER and c.stats.get("outlier_pct", 0) > OUTLIER_SHARE_THRESHOLD
    ]
    variants = {
        c.name: found
        for c in profile.columns
        if c.col_type == ColType.CATEGORY and (found := label_variants(df[c.name]))
    }
    measures = {
        "label_variants": float(len(variants)),
        "missing_cells": 100.0 * missing_cells / total_cells if total_cells else 0.0,
        "duplicate_rows": 100.0 * duplicate_rows / profile.n_rows if profile.n_rows else 0.0,
        "mixed_types": float(len(mixed)),
        "constant_columns": float(len(constant)),
        "outlier_columns": float(len(outlier_cols)),
    }

    checks: list[CheckResult] = []
    for key, cfg in HEALTH_WEIGHTS.items():
        penalty = min(cfg["cap"], cfg["points_per_unit"] * measures[key])
        checks.append(
            CheckResult(key, cfg["label"], measures[key], cfg["points_per_unit"], cfg["cap"], round(penalty, 1))
        )
    score = max(0, round(100 - sum(c.penalty for c in checks)))
    penalty_of = {c.key: c.penalty for c in checks}

    issues: list[Issue] = []
    missing_cols = sorted(
        ((c.name, c.missing_pct) for c in profile.columns if c.n_missing), key=lambda t: -t[1]
    )
    if missing_cols:
        issues.append(
            Issue(
                _severity(penalty_of["missing_cells"]),
                f"{measures['missing_cells']:.1f}% of cells are missing",
                f"{plural(len(missing_cols), 'column')} {'has' if len(missing_cols) == 1 else 'have'} gaps: "
                f"{_fmt_cols(missing_cols)}.",
                WHY["missing_cells"],
                "missing_cells",
                [n for n, _ in missing_cols],
            )
        )
    if duplicate_rows:
        issues.append(
            Issue(
                _severity(penalty_of["duplicate_rows"]),
                f"{duplicate_rows:,} duplicate rows",
                f"{measures['duplicate_rows']:.1f}% of rows are exact copies of an earlier row.",
                WHY["duplicate_rows"],
                "duplicate_rows",
            )
        )
    for col in mixed:
        n = plural(col.n_unparsed, "value") if col.n_unparsed else "Some values"
        kind = {"number": "numbers", "date": "dates", "boolean": "yes or no values"}.get(str(col.col_type),
                                                                                          str(col.col_type))
        issues.append(
            Issue(
                _severity(HEALTH_WEIGHTS["mixed_types"]["points_per_unit"]),
                f"Mixed types in '{col.name}'",
                f"{n} could not be read as {kind}, so {'it is' if col.n_unparsed == 1 else 'they are'} treated as missing.",
                WHY["mixed_types"],
                "mixed_types",
                [col.name],
            )
        )
    if constant:
        issues.append(
            Issue(
                _severity(penalty_of["constant_columns"]),
                f"{plural(len(constant), 'constant column')}",
                "Only one distinct value: " + ", ".join(c.name for c in constant[:5]) + ".",
                WHY["constant_columns"],
                "constant_columns",
                [c.name for c in constant],
            )
        )
    if outlier_cols:
        items = [(c.name, c.stats["outlier_pct"]) for c in outlier_cols]
        issues.append(
            Issue(
                _severity(penalty_of["outlier_columns"]),
                f"High outlier share in {plural(len(outlier_cols), 'column')}",
                f"Values outside 1.5 x IQR: {_fmt_cols(items)}.",
                WHY["outlier_columns"],
                "outlier_columns",
                [c.name for c in outlier_cols],
            )
        )
    if variants:
        shown = [
            f"{name}: " + "; ".join(" / ".join(spellings[:3]) for spellings in found[:2])
            + (f" and {len(found) - 2} more" if len(found) > 2 else "")
            for name, found in list(variants.items())[:3]
        ]
        more = f" Also in {plural(len(variants) - 3, 'more column')}." if len(variants) > 3 else ""
        issues.append(
            Issue(
                _severity(penalty_of["label_variants"]),
                f"Inconsistent labels in {plural(len(variants), 'column')}",
                "Spelled more than one way, differing only by capitals or spacing. " + ". ".join(shown) + "." + more,
                WHY["label_variants"],
                "label_variants",
                list(variants),
            )
        )
    ids = profile.names(ColType.ID)
    if ids:
        issues.append(
            Issue(
                "info",
                f"{plural(len(ids), 'identifier column')} excluded from charts",
                ", ".join(ids[:5]) + ".",
                WHY["id_columns"],
                "id_columns",
                ids,
            )
        )
    order = {"high": 0, "medium": 1, "low": 2, "info": 3}
    issues.sort(key=lambda i: order[i.severity])

    return HealthReport(
        score=score,
        grade=grade_for(score),
        checks=checks,
        issues=issues,
        missing_cells=missing_cells,
        total_cells=total_cells,
        duplicate_rows=duplicate_rows,
    )
